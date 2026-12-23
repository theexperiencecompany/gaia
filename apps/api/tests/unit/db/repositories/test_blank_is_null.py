"""A nullable text column that treats "" as absent stores NULL for it, on insert and on update."""

from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument


def test_an_empty_name_and_picture_are_written_as_none_on_insert() -> None:
    values = user_repository._row_values(UserDocument(email="a@b.co", name="", picture=""))

    assert values["name"] is None
    assert values["picture"] is None
