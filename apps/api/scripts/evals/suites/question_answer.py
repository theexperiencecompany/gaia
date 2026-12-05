"""question-answer suite: does a chat message answer the question GAIA's work asked the user.

Each case is a question (as ask_user words it, choices appended) and the user's next message,
labelled answers or not. Every case goes through the production builder (answer_request), the
production client (post_decisions) and the production rule (read_answer), so the suite grades
the bytes production sends.

Run:  uv run --group backend python -m scripts.evals run --suite question-answer --concurrency 4

Promotion bar: no bare yes/ok read as the answer to a pick-one question, no real answer missed.
"""

from __future__ import annotations

from pathlib import Path
import time
from typing import Final

import httpx
from pydantic import BaseModel

from app.constants.hil import HIL_JEV_MODEL_NAME
from app.services.hil.jev_client import JevUnconfiguredError, post_decisions
from app.services.hil.question_reply import answer_request, read_answer
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import register_suite
from scripts.evals.core.transport_suite import TransportSuite
from scripts.evals.core.types import Case, CaseRun, ProviderError

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "question-answer"
ANSWER_GATE: Final = "answer_outcome"


class AnswerCaseSetup(BaseModel):
    """A case's setup block: GAIA's open question and the user's next message."""

    question: str
    reply: str


class AnswerEndState(BaseModel):
    """What one graded case journals: the reading and JEV's whole answer."""

    answers: bool
    response: dict[str, object]


def answer_outcome(case: Case, run: CaseRun) -> float:
    """Pass a run whose reading matches the label; a run with no reading fails."""
    answers = (run.end_state or {}).get("answers")
    if not isinstance(answers, bool):
        return 0.0
    return 1.0 if answers is case.expected["answers"] else 0.0


EXTRA = {ANSWER_GATE: answer_outcome}


class AnswerTransport:
    """One question and reply through the production builder, client and rule, journaled whole."""

    async def run(
        self,
        case: Case,
        cfg: EvalConfig,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> CaseRun:
        del cfg, tracker
        started = time.monotonic()
        setup = AnswerCaseSetup.model_validate(case.setup)
        try:
            body = await post_decisions(*answer_request(setup.reply, setup.question))
            answers = read_answer(body)
        except (JevUnconfiguredError, httpx.HTTPError, ValueError) as e:
            raise ProviderError(provider.name, f"decisions API failed: {e}") from e
        duration_s = time.monotonic() - started
        end_state = AnswerEndState(
            answers=answers, response=body.model_dump(mode="json", exclude_none=True)
        )
        graded = "answers" if answers else "not_an_answer"
        print(f"{case.id}: want={case.expected['answers']} got={graded} ({duration_s:.2f}s)")
        tokens_in, tokens_out = body.tokens()
        return CaseRun(
            case_id=case.id,
            provider=provider.name,
            model=HIL_JEV_MODEL_NAME,
            messages=[
                {"role": "assistant", "content": setup.question},
                {"role": "user", "content": setup.reply},
            ],
            end_state=end_state.model_dump(mode="json"),
            text=graded,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            duration_s=duration_s,
        )


@register_suite("question-answer")
class QuestionAnswerSuite(TransportSuite):
    name = "question-answer"
    project = "gaia-hil"
    label = "Open-question answer classifier calibration"
    data_dir = DATA_DIR
    extra = EXTRA
    transport_type = AnswerTransport
