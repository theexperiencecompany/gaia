"""Unit tests for the comms-tier discovery tools.

The services are mocked at their seams (the workflow repository, the stream
writer); the tools themselves always run for real, so a dropped field or a
broken cap goes red here.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig

from app.agents.tools.discovery_tools import (
    MAX_DISCOVERY_RESULTS,
    search_public_workflows,
)
from app.helpers.integration_helpers import one_line
from app.models.workflow_models import PublicWorkflowRow

_USER = "user1"
_CONFIG: RunnableConfig = {"configurable": {"user_id": _USER}}
_FRONTEND = "https://app.example.com"


class TestOneLine:
    def test_none_is_empty(self) -> None:
        assert one_line(None) == ""

    def test_whitespace_runs_and_newlines_collapse_to_single_spaces(self) -> None:
        assert one_line("  Pages,\n  databases   and notes ") == "Pages, databases and notes"

    def test_a_paragraph_is_cut_at_exactly_160_characters(self) -> None:
        text = "x" * 200
        assert one_line(text) == "x" * 160


def _row(title: str, description: str, **extra: Any) -> PublicWorkflowRow:
    return PublicWorkflowRow.model_validate(
        {
            "user_id": "creator",
            "title": title,
            "description": description,
            "slug": title,
            "is_public": True,
            "prompt": "do the thing",
            "steps": [{"title": "step", "category": "gmail", "description": "d"}],
            "trigger_config": {"type": "manual"},
            "delivery": "now",
            **extra,
        }
    )


@contextmanager
def _public_workflows(rows: list[PublicWorkflowRow]) -> Generator[AsyncMock]:
    find = AsyncMock(return_value=rows)
    with (
        patch(
            "app.agents.tools.discovery_tools.workflow_repository.find_public_matching",
            find,
        ),
        patch("app.agents.tools.discovery_tools.settings") as mock_settings,
    ):
        mock_settings.FRONTEND_URL = _FRONTEND
        yield find


class TestSearchPublicWorkflows:
    """The repository does the matching; the tool shapes the reply."""

    async def test_the_query_is_split_into_search_words_for_the_repository(self) -> None:
        with _public_workflows([]) as find:
            await search_public_workflows.ainvoke({"query": "the investor update"}, _CONFIG)

        find.assert_awaited_once_with(["investor", "update"], limit=MAX_DISCOVERY_RESULTS)

    async def test_the_result_is_exactly_what_the_model_reads(self) -> None:
        rows = [
            _row("Weekly investor update", "  Summarise \n the week ", source_integration="gmail")
        ]
        with _public_workflows(rows):
            result = await search_public_workflows.ainvoke({"query": "investor"}, _CONFIG)

        assert result == {
            "workflows": [
                {
                    "title": "Weekly investor update",
                    "description": "Summarise the week",
                    "source_integration": "gmail",
                    "slug": "Weekly investor update",
                }
            ],
            "query": "investor",
            "explore_url": f"{_FRONTEND}/workflows",
        }

    async def test_always_returns_the_explore_url_because_there_is_no_chat_add(self) -> None:
        with _public_workflows([]):
            result = await search_public_workflows.ainvoke({"query": "investor"}, _CONFIG)

        assert result["workflows"] == []
        assert result["explore_url"] == f"{_FRONTEND}/workflows"

    async def test_only_slashes_are_trimmed_from_the_frontend_url(self) -> None:
        with (
            _public_workflows([]),
            patch("app.agents.tools.discovery_tools.settings") as mock_settings,
        ):
            mock_settings.FRONTEND_URL = "https://app.example.com/preX/"
            result = await search_public_workflows.ainvoke({"query": "x"}, _CONFIG)

        assert result["explore_url"] == "https://app.example.com/preX/workflows"

    async def test_the_wide_event_names_the_tool_and_counts_the_matches(self) -> None:
        rows = [_row("Digest", "inbox"), _row("Sorter", "inbox")]
        with _public_workflows(rows), patch("app.agents.tools.discovery_tools.log") as log:
            await search_public_workflows.ainvoke({"query": "inbox"}, _CONFIG)

        log.set.assert_any_call(tool={"name": "search_public_workflows", "action": "search"})
        log.set_ns.assert_called_once_with("tool", result_count=2)

    async def test_a_failure_is_logged_by_type_and_returned_as_an_error_with_the_url(
        self,
    ) -> None:
        with (
            _public_workflows([]) as find,
            patch("app.agents.tools.discovery_tools.log") as log,
        ):
            find.side_effect = RuntimeError("db gone")
            result = await search_public_workflows.ainvoke({"query": "inbox"}, _CONFIG)

        assert result == {
            "error": "Could not search public workflows: db gone",
            "query": "inbox",
            "explore_url": f"{_FRONTEND}/workflows",
        }
        log.error.assert_called_once()
        assert "Error searching public workflows" in log.error.call_args.args[0]
        assert log.error.call_args.kwargs == {"error_type": "RuntimeError"}
