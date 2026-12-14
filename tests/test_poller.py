"""The circuit breaker: an AI outage stops the round instead of failing every email."""

import pytest
from pydantic_ai.exceptions import ModelUnavailableError

from app import poller


def test_ai_outage_stops_the_round(monkeypatch):
    tried = []

    class FakeGmail:
        def list_new_message_ids(self):
            return ["msg-1", "msg-2", "msg-3"]

    def handle_message(gmail, message_id):
        tried.append(message_id)
        raise ModelUnavailableError(model_name="claude", message="overloaded")

    monkeypatch.setattr(poller, "Gmail", FakeGmail)
    monkeypatch.setattr(poller, "handle_message", handle_message)

    # The outage reaches main(), which pauses before the next poll.
    with pytest.raises(ModelUnavailableError):
        poller.poll_once()
    assert tried == ["msg-1"], "kept calling the AI while it was down"