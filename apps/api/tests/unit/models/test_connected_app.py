"""The closed set of scopes a connected app can hold, and how write implies read."""

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.models.connected_app import ConnectedAppGrant, ConnectedAppScope

pytestmark = pytest.mark.unit


class TestConnectedAppScope:
    def test_the_closed_set_is_read_and_write(self) -> None:
        assert [scope.value for scope in ConnectedAppScope] == ["gaia:read", "gaia:write"]

    def test_a_grant_that_asks_for_nothing_still_reads(self) -> None:
        assert ConnectedAppScope.granted_by([]) == [ConnectedAppScope.READ]

    def test_read_alone_grants_read_only(self) -> None:
        assert ConnectedAppScope.granted_by([ConnectedAppScope.READ]) == [ConnectedAppScope.READ]

    def test_write_implies_read(self) -> None:
        assert ConnectedAppScope.granted_by([ConnectedAppScope.WRITE]) == [
            ConnectedAppScope.READ,
            ConnectedAppScope.WRITE,
        ]

    def test_asking_twice_grants_each_scope_once(self) -> None:
        asked = [ConnectedAppScope.WRITE, ConnectedAppScope.READ, ConnectedAppScope.WRITE]

        assert ConnectedAppScope.granted_by(asked) == [
            ConnectedAppScope.READ,
            ConnectedAppScope.WRITE,
        ]


class TestConnectedAppGrantTable:
    def test_its_enums_are_plain_varchars_so_a_new_member_needs_no_alter_type(self) -> None:
        ddl = str(CreateTable(ConnectedAppGrant.__table__).compile(dialect=postgresql.dialect()))

        assert "status VARCHAR(32) NOT NULL" in ddl
        assert "revoke_reason VARCHAR(32)," in ddl
        assert "CREATE TYPE" not in ddl
