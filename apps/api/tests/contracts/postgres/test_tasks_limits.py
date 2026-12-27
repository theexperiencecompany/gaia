"""The most a payment may cost, said in words on its task: read once when the user is asked, and shown from then on.

The page the browser stopped at, the judge and the conversation log are pretend; the gate's stamps
and asking, the ledger and the task are real.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.browser_factories import refusal_info
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.ledger_world import pretend_decisions, pretend_requests
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import present
from tests.unit.services.browser.conftest import record

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.browser_host.sandbox_wire import RefusalKind
from app.constants.browser import BrowserTool, IrreversibleKind
from app.constants.general import EXECUTOR_THREAD_PREFIX
from app.models.jev_models import JevDecisionsResponse
from app.models.task_ask_models import AskCost
from app.schemas.tasks import TaskUpdateRequest
from app.services.browser import stopped
from app.services.conversation_service import get_or_create_task_conversation
from app.services.hil import gate, ledger_decide
from app.services.hil.ledger_decide import RedeemResult, decide_ledger
from app.services.hil.stamps import stamped
from app.services.hil.utils import GatedCall
from app.services.hil.when import UserClock
from app.services.tasks import judging, reading, writing
from app.utils.timezone import Timezone

IN_WORDS = "Not more than twenty bucks, please."


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture(autouse=True)
def pretend_log() -> Generator[None]:
    with pretend_decisions(), pretend_requests():
        yield


@dataclass
class Judge:
    """The small judge: how sure it is that the words set the limit, and what it was asked."""

    sure: float = 0.98
    is_down: bool = False
    asked: list[dict[str, object]] = field(default_factory=list)

    async def answer(
        self, facts: dict[str, object], questions: dict[str, object], **_: object
    ) -> JevDecisionsResponse:
        self.asked.append(facts)
        if self.is_down:
            raise TimeoutError("the judge does not answer")
        answers = {key: {"type": "noul", "noul": self.sure} for key in questions}
        return JevDecisionsResponse.model_validate({"answers": answers})


@pytest.fixture
def judge(monkeypatch: pytest.MonkeyPatch) -> Judge:
    here = Judge()
    monkeypatch.setattr(judging, "post_decisions", here.answer)
    return here


@dataclass
class Shop:
    """A task whose run stops at a button that pays."""

    task: str
    chat: str

    async def asks(self, *, total: str = "$23.40", limit: str | None = "$20") -> str:
        """Have the run ask to press it, as the gate stamps and asks; return the approval."""
        said: dict[str, object] = {"refusal_id": "r1", "why": "Buys it.", "total": total}
        args = await stamped(BrowserTool.SUBMIT, {**said, "limit": limit}, ME, self.chat)
        asked = await gate.ask_once(
            gate.LedgerCall(
                user_id=ME,
                conversation_id=self.chat,
                call=GatedCall(name=BrowserTool.SUBMIT, id="c1", args=args),
                sent=None,
                tool=AsyncMock(return_value=None),
                clock=UserClock.current(Timezone.utc()),
                owner_agent=EXECUTOR_THREAD_PREFIX,
                stream_id="stream",
                background=True,
                owner_run_type="task",
                owner_id=self.task,
            ),
            refuses=lambda _ended: False,
            work=AsyncMock(return_value="work"),
        )
        assert isinstance(asked, gate.Asked)
        return asked.approval_id

    async def cost(self) -> AskCost:
        [action] = present((await reading.get_task(ME, self.task)).ask).actions
        return present(action.cost)

    async def says_yes(self, approval: str) -> RedeemResult:
        await decide_ledger(approval, user_id=ME, kind="approve", feedback=None, via="card")
        return await ledger_decide.redeem_approved(
            approval,
            user_id=ME,
            conversation_id=self.chat,
            caller=EXECUTOR_THREAD_PREFIX,
            run_config={"configurable": {"conversation_id": self.chat}},
        )


@pytest.fixture
async def shop(
    pg_engine: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> Shop:
    await make_user(ME)
    stop = refusal_info(
        RefusalKind.NEEDS_APPROVAL, step=IrreversibleKind.PAY, summary="Click Place order"
    ).model_copy(update={"money": ["Order total: $23.40", "Gift wrap: $12"]})
    monkeypatch.setattr(stopped, "load_record", AsyncMock(return_value=record(user_id=ME)))
    monkeypatch.setattr(stopped.host_client, "read_refusal", AsyncMock(return_value=stop))
    monkeypatch.setattr(gate, "integration_name_of", AsyncMock(return_value=None))
    done = ToolExecutionResult(ok=True, resolved_name="browser_submit", output="Pressed.")
    monkeypatch.setattr(ledger_decide, "dispatch_tool", AsyncMock(return_value=done))
    world = World(pg_engine, datetime.now(UTC))
    task = await world.make(title="A marble run for Leo", body=IN_WORDS)
    return Shop(task, await get_or_create_task_conversation(ME, task, "A marble run for Leo"))


async def test_a_limit_in_words_is_read_once_and_warned_of_from_then_on(
    shop: Shop, judge: Judge
) -> None:
    """Regression: "not more than twenty bucks" was no limit, so a payment past it came without a warning."""
    approval = await shop.asks()
    assert [(await shop.cost()).over for _ in range(3)] == ["$3.40"] * 3
    assert judge.asked == [{"user_wrote": f"A marble run for Leo\n{IN_WORDS}", "amount": "$20"}]
    # What was read of their words changes nothing about the call they allow.
    assert (await shop.says_yes(approval)).ok
    assert len(judge.asked) == 1


async def test_words_that_set_no_such_limit_bring_no_warning(shop: Shop, judge: Judge) -> None:
    judge.sure = 0.45
    await shop.asks()
    cost = await shop.cost()
    assert (cost.total, cost.over) == ("$23.40", None)


async def test_a_judge_that_is_down_holds_up_no_payment_and_says_nothing(
    shop: Shop, judge: Judge
) -> None:
    judge.is_down = True
    approval = await shop.asks()
    judge.is_down = False
    assert [(await shop.cost()).over for _ in range(2)] == [None, None]
    assert len(judge.asked) == 1
    assert (await shop.says_yes(approval)).ok


async def test_words_changed_since_they_were_read_warn_of_nothing(shop: Shop, judge: Judge) -> None:
    await shop.asks()
    assert len(judge.asked) == 1
    now = TaskUpdateRequest(body="Not more than fifty bucks, please.")
    await writing.update_task(ME, shop.task, now, "UTC")
    assert (await shop.cost()).over is None


@pytest.mark.parametrize(
    ("body", "total", "limit"),
    [
        ("Not more than $20.", "$23.40", "$20"),
        (IN_WORDS, "$12", "$20"),
        (IN_WORDS, "$23.40", None),
        (IN_WORDS, "$23.40", "€20"),
    ],
    ids=["the figure stands there", "within it", "no limit", "another currency"],
)
async def test_the_judge_is_asked_only_when_its_answer_can_change_what_is_shown(
    shop: Shop, judge: Judge, body: str, total: str, limit: str | None
) -> None:
    await writing.update_task(ME, shop.task, TaskUpdateRequest(body=body), "UTC")
    await shop.asks(total=total, limit=limit)
    assert judge.asked == []
    assert (await shop.cost()).over == ("$3.40" if "$20." in body else None)
