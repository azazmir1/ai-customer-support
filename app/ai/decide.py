import asyncio

from app.ai.agent import write_reply
from app.ai.classifier import classify
from app.ai.rules import CUSTOMER_STEPS, resolve_issue
from app.ai.schemas import Decision


def decide(thread: str, has_attachments: bool = False) -> Decision:
    """Sync entry point for the poller. Concurrent callers must use decide_async on one event loop:
    the agents share one HTTP client, and its connections cannot move between event loops."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass  # No loop running in this thread: the normal case for the poller.
    else:
        raise RuntimeError(
            "decide() cannot run inside a running event loop, such as a notebook. "
            "Use `await decide_async(...)` instead, without nest_asyncio."
        )
    return _thread_event_loop().run_until_complete(decide_async(thread, has_attachments))


def _thread_event_loop() -> asyncio.AbstractEventLoop:
    """Reuse this thread's event loop across calls, so the agents keep their HTTP client open."""
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = None
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop


async def decide_async(thread: str, has_attachments: bool = False) -> Decision:
    """Run the AI steps for one email thread. The models propose, this function decides."""
    classification = await classify(thread)

    def escalate(reason: str, proposed_action: str | None = None) -> Decision:
        return Decision(
            action="escalate",
            section=classification.section,
            reply=classification.acknowledgement,
            reason=reason,
            proposed_action=proposed_action,
        )

    if has_attachments:
        return escalate("The email has attachments")
    if classification.needs_human:
        return escalate(classification.reason)

    answer = await write_reply(thread, classification.section)
    if answer.action == "escalate":
        return escalate(answer.reasoning)
    if not answer.enough_information:
        return escalate("The knowledge base does not answer this")
    if answer.issue:
        step = resolve_issue(answer.issue)
        if step not in CUSTOMER_STEPS:
            return escalate(f"Next step: {step}", proposed_action=step)
    if answer.promises_an_action:
        return escalate("The reply promises an action")

    return Decision(
        action="reply",
        section=classification.section,
        reply=answer.reply,
        reason=answer.reasoning,
    )