"""The column factories every table builds its shared columns from."""

from sqlalchemy import Column

from app.db.tables.columns import USERS_ID, system_owned_user_id_column


def test_a_system_owned_owner_may_be_null_and_goes_with_its_user() -> None:
    column = system_owned_user_id_column().column
    assert isinstance(column, Column)
    (key,) = column.foreign_keys

    assert column.nullable is True
    assert (key.target_fullname, key.ondelete) == (USERS_ID, "CASCADE")
    assert column.comment == "The owning user; NULL for a row GAIA itself owns"
