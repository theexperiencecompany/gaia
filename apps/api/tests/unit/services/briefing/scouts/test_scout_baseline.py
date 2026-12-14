"""Which call an app's baseline read makes, and how it reads the items out of the answer."""

from langchain_core.tools import BaseTool, tool
import pytest

from app.models.scout_models import SignalFields, SignalSource
from app.services.briefing.scouts.baseline import baseline_source, baseline_tool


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
            "successful": True,
            "data": {
                "labels": [{"id": "l1", "name": "bug"}],
                "issues": [
                    {
                        "id": "ENG-1",
                        "title": "Fix login",
                        "url": "https://linear.app/eng/1",
                        "state": "open",
                        "updatedAt": "2026-12-13T10:00:00Z",
                    },
                    {"id": "ENG-2", "title": "Ship brief"},
                ],
            },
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
                updated_at="updatedAt",
            ),
        )

    def test_a_title_that_is_no_plain_text_is_passed_over_for_the_next_key(self) -> None:
        """Notion's title is a rich-text list; its name-like key is read instead."""
        answer = [{"id": "p1", "title": [{"plain_text": "Roadmap"}], "name": "Roadmap"}]

        source = baseline_source(answer, "pages")

        assert source is not None
        assert (source.items_path, source.fields.title) == ("", "name")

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
