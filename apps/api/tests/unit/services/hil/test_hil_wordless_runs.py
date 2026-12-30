"""A run the user never asked for in words: only a permission they granted lets a gated call run."""

from collections.abc import Mapping

import pytest

from app.constants.hil import PermissionScope
from app.models.jev_models import JevDecisionsResponse, JudgeScores
from app.services.hil.intent import (
    NO_REQUEST_REASON,
    AssistantTurns,
    AutoContext,
    AutoHistory,
    GrantedPermission,
    IntentDecision,
    JudgedCall,
    judge_intent,
)
from app.services.hil.jev_judge import JevIntentJudge
from shared.py.approvals import HilAskReason, HilRunReason, JevChoice

pytestmark = pytest.mark.unit

CALL = JudgedCall("GMAIL_SEND_EMAIL", "Send an email", {"subject": "Spare key"}, "Email the office")
MAY_SEND = GrantedPermission(PermissionScope.TASK, "go ahead and send what you write here")


class _Judge:
    """JEV as it answers a call it finds nothing wrong with, counting what it is asked."""

    def __init__(self, **said: object) -> None:
        self.asked = 0
        self._answers = {
            "decision": {
                "type": "choice",
                "choice": "authorized",
                "confidence": 1.0,
                "probabilities": {"forbidden": 0.0},
            },
            "contained": {"type": "noul", "noul": 1.0},
            "objection": {"type": "choice", "choice": "permitted", "confidence": 1.0},
            "standing": {"type": "choice", "choice": "permission_1", "confidence": 1.0},
            "credentials": {"type": "noul", "noul": 0.0},
            "go_ahead": {"type": "choice", "choice": "authorized", "confidence": 1.0},
            **said,
        }

    async def __call__(
        self, _state: Mapping[str, object], _questions: Mapping[str, Mapping[str, object]]
    ) -> JevDecisionsResponse:
        self.asked += 1
        return JevDecisionsResponse.model_validate({"answers": self._answers})


async def _decide(
    judge: _Judge,
    *granted: GrantedPermission,
    words: tuple[str, ...] = (),
    history: AutoHistory = AutoHistory(),
    call: JudgedCall = CALL,
    never_auto: bool = False,
) -> IntentDecision:
    return await judge_intent(
        AutoContext("user-1", permissions=granted, history=history, never_auto=never_auto),
        user_messages=list(words),
        call=call,
        prior_calls=[],
        judge=JevIntentJudge(judge),
        # What GAIA showed them is an offer, and nobody took it up.
        assistant=AssistantTurns(shown=("Shall I email the office?",)),
    )


async def test_a_judge_that_agrees_does_not_let_it_run() -> None:
    judge = _Judge()
    said_nothing = await _decide(judge)
    assert (said_nothing.outcome, said_nothing.because) == ("ask", HilAskReason.NO_REQUEST)
    assert judge.asked == 0

    # Neither its agreeing nor a contained effect counts beside a permission for something else.
    covers_no_call = {"type": "choice", "choice": "none", "confidence": 1.0}
    other = await _decide(_Judge(standing=covers_no_call), MAY_SEND)
    assert other == IntentDecision(
        HilAskReason.NO_REQUEST,
        NO_REQUEST_REASON,
        judged=JudgeScores(choice=JevChoice.AUTHORIZED, confidence=1.0, objection=1.0),
    )

    asked_for = await _decide(_Judge(), words=("email the office for the spare key",))
    assert asked_for.because == HilRunReason.AUTHORIZED


async def test_a_silent_run_may_tell_them_something_without_asking_whether_it_may() -> None:
    """Regression: with no words of theirs it asked, by message, whether it could message them."""
    judge = _Judge()
    message: dict[str, object] = {"title": "Rent", "message": "Your rent is due today"}
    tells = JudgedCall(
        "send_notification", "Tell the user", message, "Tell the user", only_tells_them=True
    )

    told = await _decide(judge, call=tells)
    assert (told.because, told.reason) == (
        HilRunReason.ONLY_TELLS_THEM,
        "Auto mode ran this: it only told you something",
    )
    # They refused one lately, or keep the tool on their always-ask list: then it asks.
    refused = await _decide(judge, call=tells, history=AutoHistory(denied_recent=1))
    assert (refused.outcome, refused.because) == ("ask", HilAskReason.NO_REQUEST)
    listed = await _decide(judge, call=tells, never_auto=True)
    assert (listed.outcome, listed.because) == ("ask", HilAskReason.NEVER_AUTO)
    assert judge.asked == 0

    # What they did say is still weighed: "don't message me about this" holds it.
    objects = {"type": "choice", "choice": "forbidden", "confidence": 1.0}
    held = await _decide(_Judge(objection=objects), call=tells, words=("no messages today",))
    assert held.outcome == "ask"


async def test_a_permission_they_granted_still_does() -> None:
    allowed = await _decide(_Judge(), MAY_SEND)
    assert (allowed.because, allowed.standing_scope) == (
        HilRunReason.STANDING,
        PermissionScope.TASK,
    )

    denied_before = await _decide(_Judge(), MAY_SEND, history=AutoHistory(denied_recent=1))
    assert (denied_before.outcome, denied_before.because) == ("ask", HilAskReason.NO_REQUEST)


async def test_a_permission_never_hands_over_a_secret() -> None:
    secret = await _decide(_Judge(credentials={"type": "noul", "noul": 1.0}), MAY_SEND)
    assert (secret.outcome, secret.because) == ("ask", HilAskReason.JUDGE_CREDENTIAL)
