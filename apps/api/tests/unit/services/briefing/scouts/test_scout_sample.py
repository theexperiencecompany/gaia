"""A learn run's model reads each tool result as a row sample that keeps the result's shape."""

from datetime import UTC, datetime
import json

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.constants.scouts import (
    SCOUT_LEARN_SAMPLE_CHARS,
    SCOUT_LEARN_SAMPLE_ROWS,
    SCOUT_LEARN_SAMPLE_TEXT_CHARS,
)
from app.services.briefing.scouts.sample import row_sample, sampled_tools

_LONG = "x" * (SCOUT_LEARN_SAMPLE_TEXT_CHARS + 50)


@tool
async def _list_issues(state: str, config: RunnableConfig) -> dict[str, object]:
    """List the user's issues in a state."""
    user_id = config["configurable"]["user_id"]
    return {"for": user_id, "state": state, "data": [{"n": n} for n in range(20)]}


list_issues = _list_issues.model_copy(
    update={"name": "list_issues", "tags": ["linear"], "metadata": {"integration_id": "linear"}}
)


def test_every_list_is_cut_to_its_first_rows_and_every_text_to_its_start_at_any_depth() -> None:
    result = {"data": [{"id": n, "title": _LONG, "labels": [[_LONG] * 9]} for n in range(9)]}

    sample = json.loads(row_sample(result))

    row = {
        "id": 0,
        "title": _LONG[:SCOUT_LEARN_SAMPLE_TEXT_CHARS],
        "labels": [[_LONG[:SCOUT_LEARN_SAMPLE_TEXT_CHARS]] * SCOUT_LEARN_SAMPLE_ROWS],
    }
    assert sample == {
        "data": [{**row, "id": n} for n in range(SCOUT_LEARN_SAMPLE_ROWS)],
    }


def test_a_result_holding_a_date_is_sampled_with_the_date_as_text() -> None:
    at = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)

    assert json.loads(row_sample({"due": at, "open": True})) == {"due": str(at), "open": True}


def test_a_json_text_result_is_sampled_and_any_other_text_is_cut_whole() -> None:
    assert json.loads(row_sample(json.dumps(list(range(9))))) == list(
        range(SCOUT_LEARN_SAMPLE_ROWS)
    )
    plain = "y" * (SCOUT_LEARN_SAMPLE_CHARS + 10)
    assert row_sample(plain) == plain[:SCOUT_LEARN_SAMPLE_CHARS]


def test_a_server_guide_reaches_the_learn_whole_in_one_call() -> None:
    """Regression: PostHog's 30,718-char guide was cut at 8,000, so the learn paged it in 4 calls."""
    guide = "line of a guide\n" * (30_718 // 16)

    assert row_sample(guide) == guide


async def test_a_sampled_tool_takes_the_tools_args_and_answers_with_a_sample_of_its_result() -> (
    None
):
    sampled = sampled_tools({"list_issues": list_issues})["list_issues"]

    answer = await sampled.ainvoke(
        {"state": "open"}, config={"configurable": {"user_id": "user-7"}}
    )

    assert (sampled.name, sampled.args, sampled.tags, sampled.metadata) == (
        "list_issues",
        list_issues.args,
        ["linear"],
        {"integration_id": "linear"},
    )
    assert json.loads(answer) == {
        "for": "user-7",
        "state": "open",
        "data": [{"n": n} for n in range(SCOUT_LEARN_SAMPLE_ROWS)],
    }
