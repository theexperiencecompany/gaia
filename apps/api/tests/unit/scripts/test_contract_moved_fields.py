"""The next release's contract: each expand's old fields dropped, and the question fold run again."""

from unittest.mock import AsyncMock, MagicMock, call, patch

from scripts import (
    contract_moved_fields,
    fold_todo_questions,
    migrate_notification_details,
    migrate_todo_delivery,
)


async def test_the_contract_drops_each_moved_field_then_folds_late_questions() -> None:
    order = MagicMock()
    with (
        patch.object(migrate_todo_delivery, "contract", AsyncMock()) as todo,
        patch.object(migrate_notification_details, "contract", AsyncMock()) as notification,
        patch.object(fold_todo_questions, "migrate", AsyncMock()) as fold,
    ):
        order.attach_mock(todo, "todo")
        order.attach_mock(notification, "notification")
        order.attach_mock(fold, "fold")
        await contract_moved_fields.contract(apply=True)

    assert order.mock_calls == [call.todo(True), call.notification(True), call.fold(True)]
