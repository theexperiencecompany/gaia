"""A replayed run's cards name what ran the way the same work done live is named."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.agents.tools.core.registry import ToolRegistry
from app.models.playbook_models import PickStep, PlaybookDocument, ToolStep
from app.models.workflow_execution_models import RecordedCall
from app.services.workflow.playbook.cards import build_playbook_tool_data
from tests.factories import make_user_id

pytestmark = pytest.mark.usefixtures("fake_redis")

USER_ID = make_user_id()
AT = datetime(2026, 12, 1, tzinfo=UTC)
PLAYBOOK = PlaybookDocument(
    task_id="t1",
    user_id=USER_ID,
    description="Answer the invoices",
    task_hash="h",
    created_at=AT,
    updated_at=AT,
    steps=[
        ToolStep(
            id="mail",
            tool="execute",
            args={"tool_name": "GMAIL_FETCH_MESSAGES", "data": {"query": "is:unread"}},
        ),
        PickStep.model_validate(
            {"id": "which", "pick": {"$ask": "Which one is urgent?"}, "options": ["a", "b"]}
        ),
        ToolStep(id="note", tool="create_todo", args={"title": "x"}),
    ],
)


def _no_ui(asked_for: set[str | None]) -> Callable[[str, str], Awaitable[tuple[None, None]]]:
    async def resolve(tool_name: str, user_id: str) -> tuple[None, None]:
        asked_for.add(user_id)
        return None, None

    return resolve


async def test_the_cards_name_the_tools_that_ran_and_the_account_they_ran_as() -> None:
    trace = [
        RecordedCall(
            tool_name="GMAIL_FETCH_MESSAGES",
            args={"query": "is:unread"},
            result_digest='{"messages": []}',
            proxied=True,
            account="work@acme.com",
        ),
        RecordedCall(tool_name="create_todo", args={"title": "x"}, result_digest="made"),
    ]

    asked_for: set[str | None] = set()

    async def _owner(user_id: str | None, tool_name: str) -> None:
        asked_for.add(user_id)

    with (
        patch("app.agents.core.agent_utils.get_tool_registry", return_value=ToolRegistry()),
        patch("app.agents.core.agent_utils._resolve_mcp_ui_metadata", _no_ui(asked_for)),
        patch("app.agents.core.agent_utils.mcp_tool_owner", _owner),
    ):
        cards = await build_playbook_tool_data(trace, USER_ID, PLAYBOOK)

    shown = [card["data"] for card in cards]
    assert [(card["message"], card["inputs"], card["output"]) for card in shown] == [
        (
            "Following your usual steps",
            {
                "description": "Answer the invoices",
                "plan": ["GMAIL_FETCH_MESSAGES", "which", "create_todo"],
            },
            "Replayed 3 frozen step(s): GMAIL_FETCH_MESSAGES; which; create_todo",
        ),
        (
            "Reading your inbox",
            {"query": "is:unread", "account": "work@acme.com"},
            '{"messages": []}',
        ),
        ("Create Todo", {"title": "x"}, "made"),
    ]
    ids = {card["tool_call_id"] for card in shown}
    assert len(ids) == 3 and "None" not in ids
    assert asked_for == {USER_ID}


async def test_a_call_with_no_card_leaves_the_ones_after_it() -> None:
    trace = [
        RecordedCall(tool_name="", result_digest="x"),
        RecordedCall(tool_name="create_todo", args={"title": "x"}, result_digest="made"),
    ]

    with patch("app.agents.core.agent_utils.get_tool_registry", return_value=ToolRegistry()):
        cards = await build_playbook_tool_data(trace, USER_ID, PLAYBOOK)

    assert [card["data"]["message"] for card in cards[1:]] == ["Create Todo"]
