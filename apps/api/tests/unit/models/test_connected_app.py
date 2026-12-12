"""The closed set of scopes a connected app can hold, and how its grant is stored."""

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.models.connected_app import ConnectedAppGrant, ConnectedAppScope

pytestmark = pytest.mark.unit


class TestConnectedAppScope:
    def test_the_closed_set_is_read_and_write(self) -> None:
        assert [scope.value for scope in ConnectedAppScope] == ["gaia:read", "gaia:write"]


class TestConnectedAppGrantTable:
    def test_its_enums_are_plain_varchars_so_a_new_member_needs_no_alter_type(self) -> None:
        ddl = str(CreateTable(ConnectedAppGrant.__table__).compile(dialect=postgresql.dialect()))

        assert "status VARCHAR(32) NOT NULL" in ddl
        assert "revoke_reason VARCHAR(32)," in ddl
        assert "CREATE TYPE" not in ddl


class TestScopeColumn:
    def test_a_row_without_scopes_reads_back_as_none(self) -> None:
        """SQLAlchemy hands the type None for a missing row, as in an outer join."""
        column = ConnectedAppGrant.__table__.columns["scopes"].type

        assert column.process_result_value(None, postgresql.dialect()) is None
