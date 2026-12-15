"""Send logs, errors and AI calls to Logfire, so we can see what broke and where."""

import logging

import logfire


def setup_observability(service_name: str) -> None:
    logfire.configure(
        service_name=service_name,  # "poller" or "api": which box sent it
        send_to_logfire="if-token-present",  # no LOGFIRE_TOKEN (e.g. tests): send nothing
        console=False,  # the normal logging below already prints to the screen
    )
    logfire.instrument_pydantic_ai()  # every AI call: question, answer, time, cost
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        # Each log line goes to 2 places: the screen (Docker logs) and Logfire.
        handlers=[logging.StreamHandler(), logfire.LogfireLoggingHandler()],
        force=True,
    )