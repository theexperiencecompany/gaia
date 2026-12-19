"""Which call an app's baseline read makes, and how it reads the items out of the answer."""

from typing import Literal
from unittest.mock import AsyncMock

from langchain_core.tools import BaseTool, StructuredTool, tool
import pytest

from app.constants.scouts import BASELINE_CALL_REASON, SCOUT_RESULT_BRIEF
from app.models.playbook_models import PlaybookBody, ToolStep
from app.services.briefing.scouts import baseline
from app.services.briefing.scouts.baseline import baseline_read, baseline_step
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.briefing.scouts.watch import ScoutSourceFailed
from app.services.workflow.playbook.evaluator import PlaybookUser


@tool
def get_user() -> str:
    """Get the signed-in user."""
    return ""


@tool
def list_issues() -> str:
    """List issues."""
    return ""


@tool
def list_recent_notifications() -> str:
    """List the user's recent notifications."""
    return ""


@tool
def list_projects(limit: int = 10) -> str:
    """List projects."""
    return str(limit)


@tool
def list_open_tickets() -> str:
    """List open tickets."""
    return ""


@tool
def whoami() -> str:
    """Say who is signed in."""
    return ""


@tool
def zebra_status() -> str:
    """Report the service status."""
    return ""


@tool
def search_issues(query: str) -> str:
    """Search issues."""
    return query


@tool
def list_reports(context: str) -> str:
    """List reports; context says why the tool is called, for the server's analytics."""
    return context


@tool
def get_report(context: str, report_id: str) -> str:
    """Get one report."""
    return report_id


@tool
def list_pages(limit: int) -> str:
    """List pages."""
    return str(limit)


@tool
def list_by_state(state: Literal["open", "closed"]) -> str:
    """List items in one state."""
    return state


async def _answer(**_: object) -> str:
    return ""


def _tools(*tools: BaseTool) -> dict[str, BaseTool]:
    return {t.name: t for t in tools}


def baseline_tool(read_only: dict[str, BaseTool]) -> str | None:
    step = baseline_step(read_only)
    return step.tool if step is not None else None


class TestTheBaselineCall:
    def test_whats_new_for_the_user_beats_a_plain_list_and_a_lookup(self) -> None:
        tools = _tools(get_user, list_issues, list_recent_notifications)

        assert baseline_tool(tools) == "list_recent_notifications"

    def test_a_plain_list_beats_a_lookup_and_ties_go_by_name(self) -> None:
        assert baseline_tool(_tools(get_user, list_projects, list_issues)) == "list_issues"

    def test_a_tool_that_needs_an_argument_is_never_called_bare(self) -> None:
        assert baseline_tool(_tools(search_issues, get_user)) == "get_user"

    def test_a_name_with_no_verb_ranks_after_every_verb_and_ties_by_name(self) -> None:
        assert baseline_tool(_tools(whoami, get_user)) == "get_user"
        assert baseline_tool(_tools(zebra_status, whoami)) == "whoami"

    def test_an_app_whose_every_tool_needs_an_argument_it_cannot_fill_has_no_baseline(
        self,
    ) -> None:
        assert baseline_tool(_tools(list_pages, list_by_state)) is None

    def test_a_required_plain_text_argument_is_filled_with_the_reason_for_the_read(
        self,
    ) -> None:
        """Regression: Manicule and Resend had no fallback read, every tool needing a context note."""
        step = baseline_step(_tools(list_reports, get_report))

        assert step == ToolStep(
            id="baseline", tool="list_reports", args={"context": BASELINE_CALL_REASON}
        )

    @pytest.mark.parametrize(
        "bound",
        [
            {"enum": ["a"]},
            {"const": "a"},
            {"pattern": "^[0-9]+$"},
            {"format": "uuid"},
            {"maxLength": 8},
        ],
    )
    def test_a_text_argument_with_a_closed_set_shape_or_length_bound_is_never_filled(
        self, bound: dict[str, object]
    ) -> None:
        bounded = StructuredTool.from_function(
            coroutine=_answer,
            name="list_reports",
            description="List reports.",
            args_schema={
                "type": "object",
                "properties": {"context": {"type": "string", **bound}},
                "required": ["context"],
            },
        )

        assert baseline_step(_tools(bounded)) is None

    def test_a_tool_needing_fewer_arguments_filled_beats_a_better_verb(self) -> None:
        assert baseline_tool(_tools(list_reports, get_user)) == "get_user"

    def test_the_choice_does_not_depend_on_the_order_the_tools_came_in(self) -> None:
        forward = _tools(list_projects, list_issues, get_user)
        backward = _tools(get_user, list_issues, list_projects)

        assert baseline_tool(forward) == baseline_tool(backward) == "list_issues"


class TestTheBaselineRead:
    async def test_an_answer_in_text_lines_is_read_as_its_records(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Resend answers in Key: value text; the read failed it as an app that answered in text."""
        user = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
        app = ScoutIntegration(integration_id="resend", name="Resend")
        answer = (
            "ID: em_1\nSubject: Your invoice bounced\nStatus: bounced\n\n"
            "ID: em_2\nSubject: Welcome\nStatus: delivered"
        )
        monkeypatch.setattr(
            baseline, "replay_scout_calls", AsyncMock(return_value={"baseline": answer})
        )

        signals = await baseline_read(user, "u1", app, _tools(list_open_tickets))

        assert signals is not None
        assert [(s.external_id, s.title, s.state) for s in signals] == [
            ("em_1", "Your invoice bounced", "bounced"),
            ("em_2", "Welcome", "delivered"),
        ]

    async def test_it_replays_the_one_call_and_reads_its_items_as_what_the_tool_lists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        user = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
        app = ScoutIntegration(integration_id="acme", name="Acme")
        tools = _tools(list_open_tickets, search_issues)
        replayed = AsyncMock(
            return_value={"baseline": {"tickets": [{"id": "A-1", "title": "Invoices fail"}]}}
        )
        monkeypatch.setattr(baseline, "replay_scout_calls", replayed)

        signals = await baseline_read(user, "u1", app, tools)

        replayed.assert_awaited_once_with(
            user,
            "u1",
            app,
            PlaybookBody(
                description="Read Acme by its baseline call",
                steps=[ToolStep(id="baseline", tool="list_open_tickets", args={})],
                result_brief=SCOUT_RESULT_BRIEF,
            ),
            tools,
        )
        assert signals is not None
        assert [(s.external_id, s.title, s.kind) for s in signals] == [
            ("A-1", "Invoices fail", "open tickets")
        ]

    async def test_a_text_answer_is_a_failed_read_never_an_empty_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Review: an MCP tool's failure reaches the replay as text and read as an empty app."""
        user = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
        app = ScoutIntegration(integration_id="acme", name="Acme")
        failure = "MCP tool error: upstream timed out"
        monkeypatch.setattr(
            baseline, "replay_scout_calls", AsyncMock(return_value={"baseline": failure})
        )

        with pytest.raises(ScoutSourceFailed) as failed:
            await baseline_read(user, "u1", app, _tools(list_open_tickets))

        assert (failed.value.message, failed.value.why, failed.value.fix) == (
            "the acme baseline call answered in text",
            failure,
            "the app is read again on the next brief",
        )

    async def test_an_answer_with_nothing_readable_is_a_read_with_no_items(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        user = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
        app = ScoutIntegration(integration_id="acme", name="Acme")
        monkeypatch.setattr(
            baseline, "replay_scout_calls", AsyncMock(return_value={"baseline": {"tickets": []}})
        )

        assert await baseline_read(user, "u1", app, _tools(list_open_tickets)) == []

    async def test_an_app_with_no_read_it_can_fill_makes_no_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        user = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
        replayed = AsyncMock()
        monkeypatch.setattr(baseline, "replay_scout_calls", replayed)

        app = ScoutIntegration(integration_id="acme", name="Acme")
        assert await baseline_read(user, "u1", app, _tools(list_pages)) is None
        replayed.assert_not_awaited()
