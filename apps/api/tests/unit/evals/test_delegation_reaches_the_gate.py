"""The hand-off sends no card, so the transport records it from the work the turn started.

Without that every required delegation failed and every forbidden one passed, whatever ran.
"""

import pytest
from scripts.evals.core.gates import score_gates
from scripts.evals.core.live_chat import Turn
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites.quality import turn_record


def _delegation_score(*, delegated: bool, want: str) -> float:
    record = turn_record(Turn(message="m", reply="on it", delegated=delegated))
    case = Case(
        id="c",
        ticket="t",
        prompt="m",
        expected={"delegation": want, "score": {"gates": ["delegation"]}},
    )
    run = CaseRun(
        case_id="c",
        provider="p",
        model="m",
        messages=[{"role": "user", "content": "m"}, {"role": "assistant", "content": "on it"}],
        tool_calls=record["tool_calls"],
        text=record["text"],
    )
    return score_gates(case, run)["delegation"]


@pytest.mark.parametrize(
    ("delegated", "want", "score"),
    [
        (True, "required", 1.0),
        (False, "required", 0.0),
        (True, "forbidden", 0.0),
        (False, "forbidden", 1.0),
    ],
)
def test_the_gate_sees_whether_the_turn_started_work(
    delegated: bool, want: str, score: float
) -> None:
    assert _delegation_score(delegated=delegated, want=want) == score
