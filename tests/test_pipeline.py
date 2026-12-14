"""Retry safety of the pipeline: no duplicate replies, no silently dropped emails."""

import pytest

from app import pipeline
from app.ai.schemas import Decision
from app.gmail import PROCESSED_LABEL


class FakeGmail:
    """Stands in for Gmail: records replies and labels instead of sending them."""

    address = "support@example.com"

    def __init__(self):
        self.sent = []
        self.labels = []

    def get_message(self, message_id):
        return {"id": message_id, "threadId": "thread-1"}

    def get_thread(self, thread_id):
        return {}

    def is_escalated(self, thread):
        return False

    def send_reply(self, message, body):
        self.sent.append(body)
        return {"id": f"reply-{len(self.sent)}"}

    def add_label(self, message_id, name):
        self.labels.append(name)


class FakeDB:
    """Stands in for Supabase: keeps one event in memory, same rules as app/db.py."""

    CLAIM_TIMEOUT_MINUTES = 10

    def __init__(self):
        self.event = None
        self.ticket_status = None
        self.fail_next_ticket_update = False
        self.now = 0  # a fake clock, in minutes, so tests can jump forward in time

    def start_event(self, message_id):
        if self.event is None:
            self.event = {"id": 1, "attempts": 1, "status": "processing",
                          "reply_gmail_id": None, "result": None, "claimed_at": self.now}
            return dict(self.event)
        stale = self.now - self.event["claimed_at"] > self.CLAIM_TIMEOUT_MINUTES
        if self.event["status"] == "failed" or (self.event["status"] == "processing" and stale):
            self.event["attempts"] += 1
            self.event["status"] = "processing"
            self.event["claimed_at"] = self.now
            return dict(self.event)
        return None

    def event_status(self, message_id):
        return self.event["status"] if self.event else None

    def record_reply(self, event_id, reply_gmail_id, decision):
        self.event["reply_gmail_id"] = reply_gmail_id
        self.event["result"] = decision

    def fail_event(self, event_id, error):
        self.event["status"] = "failed"

    def finish_event(self, event_id, status, result):
        self.event["status"] = status

    def upsert_ticket(self, *args):
        return 1

    def save_message(self, *args):
        pass

    def update_ticket(self, ticket_id, status, *args):
        if self.fail_next_ticket_update:
            self.fail_next_ticket_update = False
            raise RuntimeError("Supabase hiccup")
        self.ticket_status = status


@pytest.fixture
def fakes(monkeypatch):
    """Swap the real Supabase, AI and email parsing for fakes, only inside a test."""
    gmail, db = FakeGmail(), FakeDB()
    ai_calls = []

    def fake_decide(thread_text, has_attachments):
        ai_calls.append(thread_text)
        return Decision(action="reply", section="paddle-boards", reply="Hi Tom!", reason="test")

    monkeypatch.setattr(pipeline, "db", db)
    monkeypatch.setattr(pipeline, "decide", fake_decide)
    monkeypatch.setattr(pipeline, "get_headers", lambda m: {"from": "tom@example.com", "subject": "Hi"})
    monkeypatch.setattr(pipeline, "get_body", lambda m: "Which board should I buy?")
    monkeypatch.setattr(pipeline, "skip_reason", lambda m, h, a: None)
    monkeypatch.setattr(pipeline, "format_thread", lambda t, a: "thread text")
    monkeypatch.setattr(pipeline, "has_attachments", lambda m: False)
    return gmail, db, ai_calls


def test_retry_after_sending_does_not_send_a_second_reply(fakes):
    gmail, db, ai_calls = fakes
    db.fail_next_ticket_update = True

    # Attempt 1: the reply goes out, then the ticket update fails.
    with pytest.raises(RuntimeError):
        pipeline.handle_message(gmail, "msg-1")
    assert len(gmail.sent) == 1

    # Attempt 2 (the next poll): it must finish the work without sending again.
    pipeline.handle_message(gmail, "msg-1")

    assert len(gmail.sent) == 1, "the customer got a second reply"
    assert len(ai_calls) == 1, "the AI was asked again"
    assert db.ticket_status == "answered"
    assert db.event["status"] == "processed"


def test_email_is_answered_after_a_worker_crash(fakes):
    gmail, db, ai_calls = fakes

    # A worker claims the email and then dies (e.g. out of memory): nothing else runs.
    db.start_event("msg-1")

    # Next poll, 1 minute later: the claim is fresh, so leave the email alone
    # and do NOT label it, or Gmail will never show it to us again.
    db.now = 1
    pipeline.handle_message(gmail, "msg-1")
    assert gmail.labels == [], "a crashed email was labelled and dropped"
    assert gmail.sent == []

    # 11 minutes later the claim has expired: the email is claimed again and answered.
    db.now = 12
    pipeline.handle_message(gmail, "msg-1")
    assert len(gmail.sent) == 1
    assert db.event["status"] == "processed"
    assert db.event["attempts"] == 2
    assert PROCESSED_LABEL in gmail.labels