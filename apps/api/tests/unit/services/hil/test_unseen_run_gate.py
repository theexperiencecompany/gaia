"""The gate in a run of a todo the user never sees: nothing of it asks, tells or acts for them."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.hil import HIL_STATUS_KWARG
from app.services.hil import gate

from .conftest import CONVERSATION_ID, STREAM_ID, USER_ID, make_request

MODULE = "app.services.hil.gate"
RUN = {
    "stream_id": STREAM_ID,
    "user_id": USER_ID,
    "conversation_id": CONVERSATION_ID,
    "user_messages": ["Tracked todo: Day review"],
    "execution_mode": "background",
    "active_todo_id": "todo-1",
}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hidden", "tool", "policy", "refused"),
    [
        (True, "GMAIL_SEND_EMAIL", "ask", True),
        (True, "GMAIL_SEND_EMAIL", "auto", True),
        # Allowed outright, a notification would still be how the user hears of it.
        (True, "send_notification", "allow", True),
        # A reminder fires later, on its own, from a run they never saw.
        (True, "create_reminder_tool", "allow", True),
        (False, "create_reminder_tool", "allow", False),
        (True, "update_todo", "allow", False),
        (False, "send_notification", "allow", False),
    ],
)
async def test_a_run_the_user_never_sees_reaches_them_with_nothing(
    hidden: bool, tool: str, policy: str, refused: bool
) -> None:
    ledger = MagicMock(register=AsyncMock())
    todos = MagicMock(get=AsyncMock(return_value=MagicMock(hidden=hidden)))
    with (
        patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=policy)),
        patch(f"{MODULE}.approval_ledger_repository", new=ledger),
        patch(f"{MODULE}.todo_repository", new=todos),
    ):
        result = await gate.decide_tool_call(make_request(name=tool, args={}, configurable=RUN))

    ledger.register.assert_not_awaited()
    assert (result is not None) is refused
    if result is not None:
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"
        assert "the user does not know of this run" in str(result.content)
