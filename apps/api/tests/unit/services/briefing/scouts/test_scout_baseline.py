"""Which call an app's baseline read makes, and how it reads the items out of the answer."""

from unittest.mock import AsyncMock

from langchain_core.tools import BaseTool, tool
import pytest

from app.constants.scouts import SCOUT_RESULT_BRIEF
from app.models.playbook_models import PlaybookBody, ToolStep
from app.models.scout_models import SignalFields, SignalSource
from app.services.briefing.scouts import baseline
from app.services.briefing.scouts.baseline import baseline_read, baseline_source, baseline_tool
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


def _tools(*tools: BaseTool) -> dict[str, BaseTool]:
    return {t.name: t for t in tools}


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

    def test_an_app_whose_every_tool_needs_an_argument_has_no_baseline(self) -> None:
        assert baseline_tool(_tools(search_issues)) is None

    def test_the_choice_does_not_depend_on_the_order_the_tools_came_in(self) -> None:
        forward = _tools(list_projects, list_issues, get_user)
        backward = _tools(get_user, list_issues, list_projects)

        assert baseline_tool(forward) == baseline_tool(backward) == "list_issues"


class TestReadingTheAnswer:
    def test_the_longest_list_of_objects_is_read_by_the_keys_its_first_item_holds(self) -> None:
        """Composio wraps a list in data; a short side list must not win over the items."""
        answer = {
            "data": {
                "labels": [{"id": "l1", "name": "bug"}],
                "issues": [
                    {
                        "id": "ENG-1",
                        "title": "Fix login",
                        "url": "https://linear.app/eng/1",
                        "state": "open",
                        "created_at": "2026-12-12T10:00:00Z",
                        "updatedAt": "2026-12-13T10:00:00Z",
                    },
                    {"id": "ENG-2", "title": "Ship brief"},
                ],
                "count": 2,
            },
            "successful": True,
        }

        assert baseline_source(answer, "issues") == SignalSource(
            step_id="baseline",
            kind="issues",
            items_path="data.issues",
            fields=SignalFields(
                external_id="id",
                title="title",
                url="url",
                state="state",
                created_at="created_at",
                updated_at="updatedAt",
            ),
        )

    def test_a_title_that_is_no_plain_text_is_passed_over_for_the_next_key(self) -> None:
        """Notion's title is a rich-text list; its name-like key is read instead."""
        answer = [{"id": "p1", "title": [{"plain_text": "Roadmap"}], "name": "Roadmap"}]

        source = baseline_source(answer, "pages")

        assert source is not None
        assert (source.items_path, source.fields.title) == ("", "name")

    def test_a_key_with_a_dot_is_never_a_path_and_does_not_stop_the_search(self) -> None:
        """A dotted key would read as a nested path; the lists after it are still looked at."""
        answer = {
            "v1.items": [{"id": "1", "title": "a"}, {"id": "2", "title": "b"}],
            "items": [{"id": "3", "title": "c"}],
        }

        source = baseline_source(answer, "items")

        assert source is not None and source.items_path == "items"

    def test_a_shorter_list_of_readable_items_beats_a_longer_one_of_none(self) -> None:
        """Review: two metadata rows outranked the one notification and the app read as empty."""
        answer = {
            "metadata": [{"value": 1}, {"value": 2}],
            "notifications": [{"id": "n1", "title": "urgent"}],
        }

        source = baseline_source(answer, "notifications")

        assert source is not None and source.items_path == "notifications"

    def test_lists_are_ranked_by_the_items_that_read_not_by_their_rows(self) -> None:
        """Review: a list with one readable row and two bare ones outranked two readable issues."""
        answer = {
            "metadata": [{"id": "m1", "title": "meta"}, {"value": 1}, {"value": 2}],
            "issues": [{"id": "i1", "title": "one"}, {"id": "i2", "title": "two"}],
        }

        source = baseline_source(answer, "issues")

        assert source is not None and source.items_path == "issues"

    def test_an_item_with_an_id_but_no_title_is_not_counted_as_readable(self) -> None:
        answer = {
            "people": [{"id": "1", "title": "a"}, {"id": "2"}, {"id": "3"}],
            "issues": [{"id": "i1", "title": "one"}, {"id": "i2", "title": "two"}],
        }

        source = baseline_source(answer, "issues")

        assert source is not None and source.items_path == "issues"

    def test_a_list_under_an_empty_key_is_never_chosen(self) -> None:
        """Review: an empty key gave the path "" and the extractor read the whole answer instead."""
        answer = {"": [{"id": "x", "title": "meta"}], "items": [{"id": "i", "title": "task"}]}

        source = baseline_source(answer, "items")

        assert source is not None and source.items_path == "items"

    @pytest.mark.parametrize(
        "items",
        [[{}, {"id": "i1", "title": "one"}], [{"id": "i1", "title": "one"}, {}]],
        ids=["blank-first", "blank-last"],
    )
    def test_a_blank_row_never_hides_the_readable_ones_beside_it(
        self, items: list[dict[str, str]]
    ) -> None:
        """Review: a blank first row rejected the whole list and the app read as empty."""
        source = baseline_source({"items": items}, "items")

        assert source is not None
        assert (source.items_path, source.fields.external_id, source.fields.title) == (
            "items",
            "id",
            "title",
        )

    def test_of_two_lists_as_long_the_first_is_read(self) -> None:
        answer = {"open": [{"id": "1", "title": "a"}], "closed": [{"id": "2", "title": "b"}]}

        source = baseline_source(answer, "items")

        assert source is not None and source.items_path == "open"

    def test_an_empty_id_is_passed_over_for_the_next_id_key(self) -> None:
        source = baseline_source([{"id": "", "key": "K-1", "title": "a"}], "items")

        assert source is not None and source.fields.external_id == "key"

    @pytest.mark.parametrize(
        "answer",
        [
            "plain text",
            {"count": 3},
            [{"title": "no id"}],
            [{"id": "1"}],
            [],
        ],
        ids=["text", "no-list", "no-id", "no-title", "empty"],
    )
    def test_an_answer_with_no_item_to_read_reads_as_nothing(self, answer: object) -> None:
        assert baseline_source(answer, "items") is None


class TestTheBaselineRead:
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

    async def test_an_app_with_no_bare_read_makes_no_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        user = PlaybookUser(email="ada@example.com", name="Ada", timezone="UTC")
        replayed = AsyncMock()
        monkeypatch.setattr(baseline, "replay_scout_calls", replayed)

        app = ScoutIntegration(integration_id="acme", name="Acme")
        assert await baseline_read(user, "u1", app, _tools(search_issues)) is None
        replayed.assert_not_awaited()
