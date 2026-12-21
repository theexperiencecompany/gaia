"""The todos deep link, shared by the maintenance sweep and trigger dispatch."""

import pytest

from app.constants.notifications import LinkPurpose
from app.models.tell_models import TellLink
from app.services.todos.todo_notifications import todo_link

pytestmark = pytest.mark.unit


def test_one_todo_deep_links_its_page() -> None:
    assert todo_link("todo-9") == TellLink(
        purpose=LinkPurpose.OPEN_TODO, url="/todos?todoId=todo-9"
    )


def test_several_land_on_the_todo_list() -> None:
    assert todo_link(None) == TellLink(purpose=LinkPurpose.OPEN_TODOS, url="/todos")
