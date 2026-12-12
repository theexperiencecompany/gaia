"""A nullable text column that treats "" as absent stores NULL for it, on insert and on update."""

from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.todo_models import TodoDocument, TodoUpdate
from app.models.user_models import UserDocument


def test_an_empty_name_and_picture_are_written_as_none_on_insert() -> None:
    values = user_repository._row_values(UserDocument(email="a@b.co", name="", picture=""))

    assert values["name"] is None
    assert values["picture"] is None


def test_an_empty_description_is_written_as_none_on_update() -> None:
    values = todo_repository._set_values(TodoUpdate(description="", activity_content=""))

    assert values["description"] is None
    assert values["activity_content"] is None


def test_a_real_value_is_kept() -> None:
    values = todo_repository._row_values(TodoDocument(user_id="u", title="t", description="d"))

    assert values["description"] == "d"
