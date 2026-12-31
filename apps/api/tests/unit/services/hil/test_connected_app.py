"""An outside app's call that needs approval: what it registers, what the user sees, and what the app is told."""

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import count
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel
import pytest
import time_machine

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.hil import (
    CONNECTED_APP_OWNER,
    CONNECTED_APP_REFUSAL_WINDOW,
    GMAIL_SEND_DRAFT_TOOL,
    HIL_APPROVAL_TIMEOUT_SECONDS,
)
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import ApprovalDecided, Notice, WorkOutcome
from app.models.execute_models import (
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
)
from app.models.hil_models import ApprovalLedgerDocument, ApprovalProposal
from app.models.mail_models import DraftEmail
from app.services.conversation.work_log import WorkReport
from app.services.hil.connected_app import AppCall, AppPending, app_call_verdict
from app.services.hil.draft_send import SentMail, draft_digest
from app.services.hil.fingerprint import approval_fingerprint, canonical_digest
from app.services.hil.ledger_decide import RedeemResult
from app.services.hil.policy import CallPolicy, PolicyAllow, PolicyAuto
from app.services.hil.utils import GatedApproval, GatedCall, WhyAsked
from app.utils.artifact_utils import FILE_LINKS
from shared.py.approvals import ActionResult, ApprovalOutcome, HilAskReason, HilGuardSource

MODULE = "app.services.hil.connected_app"
GATE = "app.services.hil.gate"
LEDGER_ASK = "app.services.hil.ledger_ask"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CHAT_ID = "conv-connected-apps"
CLAUDE = ConnectedApp(grant_id="grant-claude", name="Claude")
ARGS: dict[str, object] = {"title": "Buy milk"}
HEADLINE = "Add “Buy milk” to your todos"
CHAT_URL = FILE_LINKS.conversation_page(CHAT_ID)
DRAFT = DraftEmail(to=["dana@example.com"], subject="Q3 plan", body="Numbers attached.")
DRAFT_ARGS: dict[str, object] = {"draft_id": "r-42"}
WORK_ACCOUNT = "work@example.com"


class _TodoArgs(BaseModel):
    title: str


class _DraftArgs(BaseModel):
    draft_id: str


async def _create_todo(title: str) -> dict[str, str]:
    return {"title": title}


async def _send_draft(draft_id: str) -> dict[str, str]:
    return {"sent": draft_id}


TODO_TOOL = StructuredTool.from_function(
    coroutine=_create_todo, name="create_todo", description="Add a todo.", args_schema=_TodoArgs
)
DRAFT_TOOL = StructuredTool.from_function(
    coroutine=_send_draft,
    name=GMAIL_SEND_DRAFT_TOOL,
    description="Send a draft.",
    args_schema=_DraftArgs,
)
LINEAR_TOOL = StructuredTool.from_function(
    coroutine=_create_todo,
    name="LINEAR_CREATE_ISSUE",
    description="Create an issue.",
    args_schema=_TodoArgs,
    metadata={MCP_INTEGRATION_ID_METADATA_KEY: "linear", MCP_SERVER_NAME_METADATA_KEY: "Linear"},
)
# Why every gated tool here is gated: a model verdict an earlier call stored.
GUARD = HilGuardSource.CLASSIFIED
INTEGRATIONS = {"create_todo": "Todos", GMAIL_SEND_DRAFT_TOOL: "Gmail", LINEAR_TOOL.name: "Linear"}
TOOLS = {"create_todo": TODO_TOOL, GMAIL_SEND_DRAFT_TOOL: DRAFT_TOOL, LINEAR_TOOL.name: LINEAR_TOOL}


@dataclass
class _Ledger:
    """The approval ledger as one test sets it: which ask of the call it holds, and what was asked.

    No rule lives here: which rows are live, ended or twins is the repository's, proven on real
    Mongo (tests/contracts, tests/integration/real). A test says what the ledger answers.
    """

    live: ApprovalLedgerDocument | None = None
    ended: ApprovalLedgerDocument | None = None
    #: A concurrent identical ask that registered first, and answers for this one.
    twin: ApprovalLedgerDocument | None = None
    rows: list[ApprovalLedgerDocument] = field(default_factory=list)
    find_live: AsyncMock = field(default_factory=AsyncMock)
    find_latest_ended: AsyncMock = field(default_factory=AsyncMock)

    def __post_init__(self) -> None:
        self.find_live.side_effect = lambda *_: self.live
        self.find_latest_ended.side_effect = lambda *_: self.ended

    async def register(self, proposal: ApprovalProposal, approval_id: str) -> str:
        if self.twin is not None:
            return self.twin.approval_id
        self.rows.append(
            ApprovalLedgerDocument(
                **proposal.model_dump(), approval_id=approval_id, created_at=datetime.now(UTC)
            )
        )
        return approval_id

    async def get_by_approval_id(self, approval_id: str) -> ApprovalLedgerDocument | None:
        return next(
            (row for row in [*self.rows, self.twin] if row and row.approval_id == approval_id),
            None,
        )

    def only(self) -> ApprovalLedgerDocument:
        [row] = self.rows
        return row


@dataclass
class World:
    """The user's GAIA as an outside app reaches it; the edges record what reached them."""

    ledger: _Ledger
    decisions: dict[str, ApprovalDecided]
    allowed: set[tuple[str, str]]
    # (user, tool) pairs the user's auto mode would hand to the judge.
    judged: set[tuple[str, str]]
    drafts: dict[tuple[str, str | None], DraftEmail | None]
    notices: AsyncMock
    carried: AsyncMock
    finished: AsyncMock
    requested: AsyncMock
    announced: AsyncMock
    withdrawn: AsyncMock
    redeem: AsyncMock
    ports: MagicMock

    def decide(
        self,
        row: ApprovalLedgerDocument,
        outcome: ApprovalOutcome,
        *,
        action: ActionResult | None = None,
        feedback: str | None = None,
    ) -> None:
        self.decisions[row.approval_id] = ApprovalDecided(
            id=f"decided:{row.approval_id}",
            approval_id=row.approval_id,
            outcome=outcome,
            action=action,
            feedback=feedback,
        )

    def announced_approval(self) -> GatedApproval:
        [announced] = self.announced.call_args_list
        assert announced.kwargs == {"background": True}
        return announced.args[0]


@pytest.fixture
def world(logged_work: AsyncMock) -> Iterator[World]:
    ledger = _Ledger()
    decisions: dict[str, ApprovalDecided] = {}
    allowed: set[tuple[str, str]] = set()
    judged: set[tuple[str, str]] = set()
    drafts: dict[tuple[str, str | None], DraftEmail | None] = {}

    async def policy(
        user_id: str,
        name: str,
        args: dict[str, object],
        tool: Callable[[], Awaitable[BaseTool]],
    ) -> CallPolicy:
        allows = (user_id, name) in allowed and args == ARGS and await tool() is TOOLS[name]
        if allows:
            return PolicyAllow()
        return (
            PolicyAuto(GUARD) if (user_id, name) in judged else WhyAsked(HilAskReason.MODE, GUARD)
        )

    async def chat(user_id: str) -> str:
        return CHAT_ID if user_id == USER_ID else "conv-some-other-chat"

    async def read_draft(user_id: str, call: GatedCall) -> SentMail | None:
        if user_id != USER_ID or call.name != GMAIL_SEND_DRAFT_TOOL or call.args != DRAFT_ARGS:
            return None
        return SentMail(drafts[(str(call.args["draft_id"]), call.account)])

    async def decision(
        conversation_id: str, user_id: str, approval_id: str
    ) -> ApprovalDecided | None:
        assert (conversation_id, user_id) == (CHAT_ID, USER_ID)
        return decisions.get(approval_id)

    async def integration(name: str, tool: Callable[[], Awaitable[BaseTool]]) -> str | None:
        return INTEGRATIONS[name] if await tool() is TOOLS[name] else None

    ids = count(1)
    with (
        patch("app.services.hil.policy.call_policy", policy),
        patch(f"{MODULE}.connected_apps_chat", chat),
        patch(f"{MODULE}.read_sent_mail", read_draft),
        patch(f"{MODULE}.logged_decision", decision),
        patch(f"{GATE}.integration_name_of", integration),
        patch(f"{LEDGER_ASK}.integration_name_of", integration),
        patch(f"{MODULE}.runtime_ports") as ports,
        patch(f"{MODULE}.accept", AsyncMock()) as notices,
        patch(f"{MODULE}.record_work_carried", AsyncMock(return_value=True)) as carried,
        patch(f"{MODULE}.record_work_finished", AsyncMock()) as finished,
        patch(f"{MODULE}.redeem_approved", AsyncMock()) as redeem,
        patch(f"{LEDGER_ASK}.new_approval_id", side_effect=lambda: f"ap_{next(ids):010d}"),
        patch(f"{LEDGER_ASK}.announce_approval", autospec=True) as announced,
        patch(f"{LEDGER_ASK}.record_approval_decided", AsyncMock()) as withdrawn,
        patch.object(approval_ledger_repository, "find_live", ledger.find_live),
        patch.object(approval_ledger_repository, "find_latest_ended", ledger.find_latest_ended),
        patch.object(approval_ledger_repository, "register", ledger.register),
        patch.object(approval_ledger_repository, "get_by_approval_id", ledger.get_by_approval_id),
    ):
        yield World(
            ledger,
            decisions,
            allowed,
            judged,
            drafts,
            notices,
            carried,
            finished,
            logged_work,
            announced,
            withdrawn,
            redeem,
            ports,
        )


def _app_call(
    name: str = "create_todo",
    args: dict[str, object] | None = None,
    account: str | None = None,
    app: ConnectedApp = CLAUDE,
    timezone: str = "UTC",
) -> AppCall:
    tool = TOOLS[name]
    config: RunnableConfig = {"configurable": {"user_timezone": timezone}}
    return AppCall(
        user_id=USER_ID,
        app=app,
        resolved=ResolvedTool(name, tool, is_integration=False, exposed=True),
        args=ARGS if args is None else args,
        account=account,
        config=config,
    )


async def _pending(call: AppCall | None = None) -> AppPending:
    verdict = await app_call_verdict(call or _app_call())
    assert isinstance(verdict, AppPending), verdict
    return verdict


@pytest.mark.unit
class TestAnAsk:
    async def test_a_call_the_user_allows_runs_now_and_asks_nothing(self, world: World) -> None:
        world.allowed.add((USER_ID, "create_todo"))

        verdict = await app_call_verdict(_app_call())

        assert verdict is None
        assert world.ledger.rows == []
        world.notices.assert_not_awaited()

    async def test_the_ask_is_registered_in_the_connected_apps_chat_as_the_apps_own(
        self, world: World
    ) -> None:
        await _pending(_app_call(account=WORK_ACCOUNT))

        row = world.ledger.only()
        task_id = row.task_id
        assert task_id is not None and UUID(task_id)
        assert row.model_dump(exclude={"approval_id", "created_at", "task_id"}) == (
            ApprovalLedgerDocument(
                approval_id=row.approval_id,
                conversation_id=CHAT_ID,
                user_id=USER_ID,
                fingerprint=approval_fingerprint(
                    "create_todo", ARGS, WORK_ACCOUNT, grant=CLAUDE.grant_id
                ),
                tool_name="create_todo",
                tool_key="create_todo",
                args=ARGS,
                account=WORK_ACCOUNT,
                summary=f"{HEADLINE} as {WORK_ACCOUNT}",
                preview='{"title": "Buy milk"}',
                about="Todos",
                owner_agent=CLAUDE.grant_id,
                proposing_run_id=task_id,
                owner_run_type=CONNECTED_APP_OWNER,
                owner_id=CLAUDE.grant_id,
                approved_draft_digest=None,
            ).model_dump(exclude={"approval_id", "created_at", "task_id"})
        )

    async def test_an_auto_mode_call_asks_because_an_outside_app_made_it(
        self, world: World
    ) -> None:
        world.judged.add((USER_ID, LINEAR_TOOL.name))

        await _pending(_app_call(LINEAR_TOOL.name))

        announced = world.announced_approval()
        assert (announced.why, announced.integration_id) == (
            WhyAsked(HilAskReason.CONNECTED_APP, GUARD),
            "linear",
        )
        [requested] = world.requested.await_args_list
        # No line on the card: the judge never ran, so there is nothing it found to explain.
        assert requested.args[2].auto_reason is None

    async def test_the_user_is_told_which_app_asks_and_gets_the_card_at_once(
        self, world: World
    ) -> None:
        await _pending(_app_call(account=WORK_ACCOUNT))

        row = world.ledger.only()
        [notice_call] = world.notices.await_args_list
        assert notice_call.args == (
            world.ports.return_value,
            CHAT_ID,
            USER_ID,
            Notice(
                id=f"app-ask:{row.task_id}",
                text=f"Claude wants to do this through your GAIA: {HEADLINE} as {WORK_ACCOUNT}",
                origin="connected app Claude (grant grant-claude)",
            ),
        )
        world.carried.assert_awaited_once_with(CHAT_ID, USER_ID, row.task_id, detached=True)
        announced = world.announced_approval()
        assert announced.description.headline == f"{HEADLINE} as {WORK_ACCOUNT}"
        assert announced == GatedApproval(
            approval_id=row.approval_id,
            stream_id=str(row.task_id),
            user_id=USER_ID,
            conversation_id=CHAT_ID,
            tool_call=GatedCall(
                name="create_todo", id=str(row.task_id), args=ARGS, account=WORK_ACCOUNT
            ),
            summary=f"{HEADLINE} as {WORK_ACCOUNT}",
            description=announced.description,
            integration_name="Todos",
            why=WhyAsked(HilAskReason.MODE, GUARD),
            integration_id=None,
        )
        assert announced.description.headline == announced.summary
        [requested] = world.requested.await_args_list
        logged = requested.args[2]
        assert (requested.args[:2], logged.task_id, logged.approval_id) == (
            (CHAT_ID, USER_ID),
            row.task_id,
            row.approval_id,
        )
        assert (logged.gated_tool_name, logged.integration_name, logged.args_preview) == (
            "create_todo",
            "Todos",
            ARGS,
        )

    async def test_the_asks_work_ends_at_once_without_a_word_to_the_user(
        self, world: World
    ) -> None:
        await _pending()

        row = world.ledger.only()
        world.finished.assert_awaited_once_with(
            CHAT_ID,
            USER_ID,
            row.task_id,
            WorkOutcome.DONE,
            WorkReport(text="", nothing_for_user=True),
        )

    async def test_the_app_is_told_where_the_user_decides_and_to_call_again(
        self, world: World
    ) -> None:
        verdict = await _pending()

        row = world.ledger.only()
        assert verdict.link == ApprovalLink(approval_id=row.approval_id, url=CHAT_URL)
        assert verdict.error.kind is DispatchErrorKind.APPROVAL_PENDING
        assert HEADLINE in verdict.error.detail
        assert "'create_todo'" in verdict.error.detail
        assert CHAT_URL in verdict.error.hint
        assert (
            f"Calling again before they decide returns this same request ({row.approval_id})."
            in verdict.error.hint
        )

    async def test_a_chat_that_refuses_the_ask_registers_nothing(self, world: World) -> None:
        world.carried.return_value = False

        with pytest.raises(RuntimeError, match="grant-claude"):
            await app_call_verdict(_app_call())

        assert world.ledger.rows == []

    async def test_a_draft_send_asks_about_the_email_and_pins_its_content(
        self, world: World
    ) -> None:
        world.drafts[("r-42", WORK_ACCOUNT)] = DRAFT

        verdict = await _pending(_app_call(GMAIL_SEND_DRAFT_TOOL, DRAFT_ARGS, WORK_ACCOUNT))

        row = world.ledger.only()
        digest = draft_digest(DRAFT)
        assert row.approved_draft_digest == digest
        assert row.fingerprint == approval_fingerprint(
            GMAIL_SEND_DRAFT_TOOL,
            DRAFT_ARGS,
            WORK_ACCOUNT,
            draft_hash=digest,
            grant=CLAUDE.grant_id,
        )
        assert "dana@example.com" in row.summary and "Q3 plan" in row.summary
        assert "r-42" not in verdict.error.detail

    async def test_a_draft_gmail_cannot_read_is_asked_about_by_its_id(self, world: World) -> None:
        world.drafts[("r-42", None)] = None

        await _pending(_app_call(GMAIL_SEND_DRAFT_TOOL, DRAFT_ARGS))

        row = world.ledger.only()
        assert row.approved_draft_digest is None
        assert row.fingerprint == approval_fingerprint(
            GMAIL_SEND_DRAFT_TOOL, DRAFT_ARGS, None, grant=CLAUDE.grant_id
        )

    async def test_an_mcp_tools_ask_names_its_integration_and_keys_its_rules_by_server(
        self, world: World
    ) -> None:
        await _pending(_app_call(LINEAR_TOOL.name))

        row = world.ledger.only()
        assert row.summary == "Create issue “Buy milk” in Linear"
        assert row.tool_key == "mcp:linear:Linear"

    @time_machine.travel(datetime(2026, 12, 8, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_date_in_the_ask_reads_on_the_users_own_calendar(self, world: World) -> None:
        due: dict[str, object] = {"title": "Buy milk", "due_date": "2026-12-09"}

        await _pending(_app_call(args=due, timezone="Pacific/Kiritimati"))

        assert world.ledger.only().summary == "Add “Buy milk” to your todos for today"


@pytest.mark.unit
class TestCallingAgain:
    async def test_before_the_user_decides_it_returns_the_same_request(self, world: World) -> None:
        first = await _pending()
        world.ledger.live = world.ledger.only()

        again = await _pending()

        assert again == first
        assert len(world.ledger.rows) == 1
        world.announced.assert_called_once()
        world.notices.assert_awaited_once()

    async def test_another_apps_identical_call_is_looked_up_and_asked_as_its_own(
        self, world: World
    ) -> None:
        cursor = ConnectedApp(grant_id="grant-cursor", name="Cursor")
        first = await _pending()

        other = await _pending(_app_call(app=cursor))

        assert other.link.approval_id != first.link.approval_id
        assert [row.owner_id for row in world.ledger.rows] == ["grant-claude", "grant-cursor"]
        assert [looked_up.args for looked_up in world.ledger.find_live.await_args_list] == [
            (approval_fingerprint("create_todo", ARGS, None, grant=app.grant_id), CHAT_ID)
            for app in (CLAUDE, cursor)
        ]

    async def test_once_approved_it_runs_through_the_approval_as_the_app(
        self, world: World
    ) -> None:
        await _pending()
        row = world.ledger.live = world.ledger.only()
        world.decide(row, ApprovalOutcome.APPROVED)
        ran = ToolExecutionResult(ok=True, resolved_name="create_todo", output={"id": "t-1"})
        world.redeem.return_value = RedeemResult(
            ok=True, approval_id=row.approval_id, action=None, detail="", result=ran
        )
        call = _app_call()

        verdict = await app_call_verdict(call)

        assert verdict == ran
        world.redeem.assert_awaited_once_with(
            row.approval_id,
            user_id=USER_ID,
            conversation_id=CHAT_ID,
            caller=CLAUDE.grant_id,
            run_config=call.config,
        )

    async def test_an_approved_call_that_did_not_run_says_why_and_not_to_retry(
        self, world: World
    ) -> None:
        await _pending()
        row = world.ledger.live = world.ledger.only()
        world.decide(row, ApprovalOutcome.APPROVED)
        world.redeem.return_value = RedeemResult(
            ok=False, approval_id=row.approval_id, action=None, detail="already redeemed"
        )

        verdict = await app_call_verdict(_app_call())

        assert isinstance(verdict, DispatchError), verdict
        assert verdict.kind is DispatchErrorKind.APPROVAL_NOT_RUN
        assert "already redeemed" in verdict.detail
        assert verdict.hint.startswith("Tell the user what happened")

    async def test_an_approval_with_a_change_runs_nothing_and_names_the_change(
        self, world: World
    ) -> None:
        await _pending()
        world.ledger.live = world.ledger.only()
        world.decide(world.ledger.live, ApprovalOutcome.APPROVED, feedback="make it oat milk")

        verdict = await app_call_verdict(_app_call())

        world.redeem.assert_not_awaited()
        assert isinstance(verdict, DispatchError), verdict
        assert verdict.kind is DispatchErrorKind.APPROVAL_NOT_RUN
        assert "make it oat milk" in verdict.detail
        assert verdict.detail.endswith("Nothing was run.")
        assert verdict.hint.startswith("Make that change and call again")

    async def test_an_approval_whose_run_already_happened_is_never_redeemed_again(
        self, world: World
    ) -> None:
        first = await _pending()
        world.ledger.live = world.ledger.only()
        world.decide(world.ledger.live, ApprovalOutcome.APPROVED, action=ActionResult.EXECUTED)

        verdict = await app_call_verdict(_app_call())

        world.redeem.assert_not_awaited()
        assert verdict == first

    async def test_only_a_declined_or_lapsed_ask_refuses_the_call(self, world: World) -> None:
        await _pending()

        [looked_up] = world.ledger.find_latest_ended.await_args_list
        assert looked_up.args == (
            approval_fingerprint("create_todo", ARGS, None, grant=CLAUDE.grant_id),
            CHAT_ID,
            frozenset({ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED}),
        )


@pytest.mark.unit
class TestARefusal:
    async def test_a_declined_call_is_refused_with_the_users_words_until_the_window_ends(
        self, world: World
    ) -> None:
        await _pending()
        row = world.ledger.only()
        decided_at = datetime.now(UTC)
        world.ledger.ended = row.model_copy(
            update={"outcome": ApprovalOutcome.DENIED, "decided_at": decided_at}
        )
        world.decide(row, ApprovalOutcome.DENIED, feedback="not today")

        refused = await app_call_verdict(_app_call())

        asks_again = (decided_at + CONNECTED_APP_REFUSAL_WINDOW).strftime("%Y-%m-%d %H:%M UTC")
        assert isinstance(refused, DispatchError), refused
        assert refused.kind is DispatchErrorKind.APPROVAL_DENIED
        assert "'create_todo'" in refused.detail
        assert "'not today'" in refused.detail
        assert refused.hint.startswith("Nothing was run. Do not call it again")
        assert refused.hint.endswith(f"after {asks_again}.")
        assert len(world.ledger.rows) == 1

    async def test_a_declined_call_asks_again_once_its_window_has_passed(
        self, world: World
    ) -> None:
        first = await _pending()
        row = world.ledger.only()
        decided_at = datetime.now(UTC)
        world.ledger.ended = row.model_copy(
            update={"outcome": ApprovalOutcome.DENIED, "decided_at": decided_at}
        )
        world.decide(row, ApprovalOutcome.DENIED)

        ends = decided_at + CONNECTED_APP_REFUSAL_WINDOW
        with time_machine.travel(ends - timedelta(seconds=1), tick=False):
            refused = await app_call_verdict(_app_call())
        with time_machine.travel(ends, tick=False):
            asked = await _pending()

        assert isinstance(refused, DispatchError), refused
        assert refused.kind is DispatchErrorKind.APPROVAL_DENIED
        assert refused.detail.endswith(f"({row.summary}).")
        assert asked.link.approval_id != first.link.approval_id

    async def test_a_call_asked_again_after_its_window_tells_the_app_the_user_declined_it(
        self, world: World
    ) -> None:
        await _pending()
        row = world.ledger.only()
        decided_at = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
        world.ledger.ended = row.model_copy(
            update={"outcome": ApprovalOutcome.DENIED, "decided_at": decided_at, "feedback": "no"}
        )
        world.decide(row, ApprovalOutcome.DENIED, feedback="no")

        with time_machine.travel(decided_at + CONNECTED_APP_REFUSAL_WINDOW, tick=False):
            asked = await _pending()

        assert asked.error.hint.endswith(
            " The user denied this exact call at 2026-12-01T09:00:00+00:00, saying 'no'. "
            "Only re-ask if something changed or the user asked for it."
        )

    async def test_a_lapsed_request_is_refused_until_a_window_after_its_lapse(
        self, world: World
    ) -> None:
        first = await _pending()
        row = world.ledger.only()
        assert row.created_at is not None
        lapsed_at = row.created_at + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS)
        world.ledger.ended = row.model_copy(update={"outcome": ApprovalOutcome.EXPIRED})
        world.decide(row, ApprovalOutcome.EXPIRED)

        ends = lapsed_at + CONNECTED_APP_REFUSAL_WINDOW
        with time_machine.travel(ends - timedelta(seconds=1), tick=False):
            refused = await app_call_verdict(_app_call())
        with time_machine.travel(ends + timedelta(seconds=1), tick=False):
            asked = await _pending()

        assert isinstance(refused, DispatchError), refused
        assert refused.kind is DispatchErrorKind.APPROVAL_EXPIRED
        assert refused.hint.startswith("Nothing was run. Ask the user whether they still want it")
        assert refused.hint.endswith(f"after {ends.strftime('%Y-%m-%d %H:%M UTC')}.")
        assert asked.link.approval_id != first.link.approval_id

    async def test_a_lapsed_request_with_no_creation_time_fails_loud(self, world: World) -> None:
        await _pending()
        row = world.ledger.only()
        world.ledger.ended = row.model_copy(
            update={"outcome": ApprovalOutcome.EXPIRED, "created_at": None}
        )
        world.decide(row, ApprovalOutcome.EXPIRED)

        with pytest.raises(ValueError, match=row.approval_id):
            await app_call_verdict(_app_call())


@pytest.mark.unit
class TestARaceForTheSameCall:
    """Two identical asks at once: the one registered first answers for both."""

    async def _lose_the_race(self, world: World, twin: ApprovalLedgerDocument) -> object:
        world.ledger.twin = twin
        return await app_call_verdict(_app_call())

    def _twin(
        self, *, outcome: ApprovalOutcome | None = None, created_at: datetime | None = None
    ) -> ApprovalLedgerDocument:
        return ApprovalLedgerDocument(
            approval_id="ap_twin000001",
            conversation_id=CHAT_ID,
            user_id=USER_ID,
            fingerprint=approval_fingerprint("create_todo", ARGS, None, grant=CLAUDE.grant_id),
            tool_name="create_todo",
            summary="the twin's ask",
            outcome=outcome,
            created_at=created_at or datetime.now(UTC),
        )

    async def test_a_pending_twin_is_the_request_the_app_is_pointed_at(self, world: World) -> None:
        verdict = await self._lose_the_race(world, self._twin())

        assert isinstance(verdict, AppPending)
        assert verdict.link == ApprovalLink(approval_id="ap_twin000001", url=CHAT_URL)
        assert "the twin's ask" in verdict.error.detail
        world.withdrawn.assert_awaited_once()
        world.announced.assert_not_called()

    async def test_a_twin_whose_lapse_is_logged_but_not_yet_on_its_row_is_still_the_request(
        self, world: World
    ) -> None:
        long_ago = datetime.now(UTC) - 3 * CONNECTED_APP_REFUSAL_WINDOW
        twin = self._twin(created_at=long_ago)
        world.decide(twin, ApprovalOutcome.EXPIRED)

        verdict = await self._lose_the_race(world, twin)

        assert isinstance(verdict, AppPending)
        assert verdict.link == ApprovalLink(approval_id="ap_twin000001", url=CHAT_URL)
        assert "'create_todo'" in verdict.error.detail
        assert "the twin's ask" in verdict.error.detail

    async def test_an_approved_twin_runs_through_its_approval(self, world: World) -> None:
        twin = self._twin(outcome=ApprovalOutcome.APPROVED)
        world.decide(twin, ApprovalOutcome.APPROVED)
        ran = ToolExecutionResult(ok=True, resolved_name="create_todo", output={"id": "t-1"})
        world.redeem.return_value = RedeemResult(
            ok=True, approval_id=twin.approval_id, action=None, detail="", result=ran
        )

        verdict = await self._lose_the_race(world, twin)

        assert verdict == ran


def test_a_draft_digest_covers_only_what_the_draft_fills_in() -> None:
    """A field added to the email later must not void approvals that are still waiting."""
    filled = {"to": ["dana@example.com"], "subject": "Q3 plan", "body": "Numbers attached."}
    assert draft_digest(DRAFT) == canonical_digest(filled)
