"""The todos deep link a message GAIA writes about todos carries as its button.

Shared by the maintenance sweep and trigger dispatch, so both open a todo the same way.
"""

from app.constants.notifications import LinkPurpose
from app.models.tell_models import TellLink


def todo_link(todo_id: str | None) -> TellLink:
    """Link one todo's page, or the todo list when the message is about several."""
    if todo_id is None:
        return TellLink(purpose=LinkPurpose.OPEN_TODOS, url="/todos")
    return TellLink(purpose=LinkPurpose.OPEN_TODO, url=f"/todos?todoId={todo_id}")
