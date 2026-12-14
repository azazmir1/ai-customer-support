import logging
from email.utils import parseaddr

from app import db
from app.ai.decide import decide
from app.ai.schemas import Decision
from app.gmail import (
    ESCALATED_LABEL,
    PROCESSED_LABEL,
    Gmail,
    format_thread,
    get_body,
    get_headers,
    has_attachments,
)
from pydantic_ai.exceptions import (
    ModelAuthenticationError,
    ModelConnectionError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelServerError,
    ModelUnavailableError,
)

from app.guards import skip_reason

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3

# Errors that mean the AI itself is down or unusable, not that this email is a problem.
# Every email would fail the same way, so they never use up an email's attempts.
OUTAGE_ERRORS = (
    ModelUnavailableError,  # overloaded or temporarily unavailable
    ModelServerError,  # 5xx
    ModelRateLimitError,  # 429: too many requests
    ModelConnectionError,  # network failure or timeout
    ModelQuotaExceededError,  # out of credits
    ModelAuthenticationError,  # API key wrong or revoked
)


def handle_message(gmail: Gmail, message_id: str) -> None:
    event = db.start_event(message_id)
    if event is None:
        if db.event_status(message_id) in ("processing", "failed"):
            # Still being handled, or waiting for its retry backoff (or its worker
            # crashed less than CLAIM_TIMEOUT ago). Leave it unlabelled: a later poll
            # claims it again once the wait is over.
            return
        # Already finished; it only missed its label.
        gmail.add_label(message_id, PROCESSED_LABEL)
        return
    try:
        status, result = process(gmail, message_id, event)
        gmail.add_label(message_id, PROCESSED_LABEL)
        db.finish_event(event["id"], status, result)
        logger.info("%s %s %s", message_id, status, result)
    except OUTAGE_ERRORS as error:
        # Not this email's fault: give the attempt back. The poller pauses until the
        # AI is reachable again, then this email is retried.
        db.release_event(event["id"], str(error))
        raise
    except Exception as error:
        db.fail_event(event["id"], str(error))
        if event["attempts"] >= MAX_ATTEMPTS:
            gmail.add_label(message_id, PROCESSED_LABEL)
        raise


def process(gmail: Gmail, message_id: str, event: dict) -> tuple[str, dict]:
    message = gmail.get_message(message_id)
    headers = get_headers(message)

    reason = skip_reason(message, headers, gmail.address)
    if reason:
        return "skipped", {"reason": reason}

    sender = parseaddr(headers.get("from", ""))[1]
    ticket_id = db.upsert_ticket(message["threadId"], sender, headers.get("subject", ""))
    db.save_message(ticket_id, message_id, "in", sender, get_body(message))

    if event["reply_gmail_id"]:
        # A retry: the reply already went out last time. Reuse the saved decision
        # instead of asking the AI again and sending the customer a second email.
        decision = Decision.model_validate(event["result"])
        reply_id = event["reply_gmail_id"]
    else:
        thread = gmail.get_thread(message["threadId"])
        if gmail.is_escalated(thread):
            # A colleague owns this thread until they remove the needs-human label.
            return "skipped", {"reason": "thread is escalated"}

        decision = decide(format_thread(thread, gmail.address), has_attachments(message))
        sent = gmail.send_reply(message, decision.reply)
        reply_id = sent["id"]
        # Checkpoint right after sending, before anything else can fail.
        db.record_reply(event["id"], reply_id, decision.model_dump())

    db.save_message(ticket_id, reply_id, "out", gmail.address, decision.reply)
    if decision.action == "escalate":
        gmail.add_label(message_id, ESCALATED_LABEL)
        db.update_ticket(ticket_id, "escalated", decision.section, decision.proposed_action)
    else:
        db.update_ticket(ticket_id, "answered", decision.section)
    return "processed", decision.model_dump()  