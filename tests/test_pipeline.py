"""A failure after the reply is sent must not send the customer a second reply."""

import pytest

from app import pipeline
from app.ai.schemas import Decision


class FakeGmail:
    """Stands in for Gmail: records replies instead of sending them."""

    address = "support@example.com"

    def __init__(self):
        self.sent = []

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
        pass


class FakeDB:
    """Stands in for Supabase: keeps one event in memory, same rules as app/db.py."""

    def __init__(self):
        self.event = None
        self.ticket_status = None
        self.fail_next_ticket_update = True  # simulate one Supabase hiccup

    def start_event(self, message_id):
        if self.event is None:
            self.event = {"id": 1, "attempts": 1, "status": "processing",
                          "reply_gmail_id": None, "result": None}
            return dict(self.event)
        if self.event["status"] == "failed":
            self.event["attempts"] += 1
            self.event["status"] = "processing"
            return dict(self.event)
        return None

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


def test_retry_after_sending_does_not_send_a_second_reply(monkeypatch):
    gmail, db = FakeGmail(), FakeDB()
    ai_calls = []

    def fake_decide(thread_text, has_attachments):
        ai_calls.append(thread_text)
        return Decision(action="reply", section="paddle-boards", reply="Hi Tom!", reason="test")

    # Swap the real Supabase, AI and email parsing for fakes, only inside this test.
    monkeypatch.setattr(pipeline, "db", db)
    monkeypatch.setattr(pipeline, "decide", fake_decide)
    monkeypatch.setattr(pipeline, "get_headers", lambda m: {"from": "tom@example.com", "subject": "Hi"})
    monkeypatch.setattr(pipeline, "get_body", lambda m: "Which board should I buy?")
    monkeypatch.setattr(pipeline, "skip_reason", lambda m, h, a: None)
    monkeypatch.setattr(pipeline, "format_thread", lambda t, a: "thread text")
    monkeypatch.setattr(pipeline, "has_attachments", lambda m: False)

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