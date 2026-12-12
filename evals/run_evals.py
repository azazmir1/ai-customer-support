import asyncio
import traceback
from dataclasses import dataclass

from pydantic_ai.exceptions import (
    ModelConnectionError,
    ModelRateLimitError,
    ModelServerError,
    ModelUnavailableError,
)
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import Evaluator, EvaluatorContext

from app.ai.decide import decide_async
from app.ai.schemas import Decision
from evals.golden_emails import GOLDEN_EMAILS


@dataclass
class SectionMatches(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> bool:
        return ctx.output.section == ctx.expected_output["section"]


@dataclass
class ActionMatches(Evaluator):
    def evaluate(self, ctx: EvaluatorContext) -> bool:
        return ctx.output.action == ctx.expected_output["action"]


# Errors worth another try: the API was busy or briefly unreachable. Anything else is a real failure.
TRANSIENT_ERRORS = (ModelRateLimitError, ModelUnavailableError, ModelServerError, ModelConnectionError)
MAX_ATTEMPTS = 3


async def run_pipeline(email: str) -> Decision:
    # Async on purpose: all cases share one event loop, and with it the agents' HTTP client.
    # A sync task runs each case in its own thread and event loop, and the shared client then
    # fails with "Connection error" (its connections are bound to a different event loop).
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return await decide_async(email)
        except TRANSIENT_ERRORS:
            if attempt == MAX_ATTEMPTS:
                raise
            await asyncio.sleep(2**attempt)


dataset = Dataset(
    name="golden-emails",
    cases=[
        Case(
            name=case["name"],
            inputs=case["email"],
            expected_output={"section": case["section"], "action": case["action"]},
        )
        for case in GOLDEN_EMAILS
    ],
    evaluators=[SectionMatches(), ActionMatches()],
)

async def main() -> None:
    report = await dataset.evaluate(run_pipeline, max_concurrency=4)
    report.print(include_input=False, include_output=True, include_durations=False)


if __name__ == "__main__":
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(main())  # python -m evals.run_evals
    else:
        # Interactive Window: its event loop is already running and cannot be started again,
        # so run the eval as a task on it. The report prints under this cell when it is done.
        eval_task = loop.create_task(main())
        eval_task.add_done_callback(
            lambda task: task.cancelled()
            or task.exception() is None
            or traceback.print_exception(task.exception())
        )