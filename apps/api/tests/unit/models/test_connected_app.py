"""The closed sets a connected app is described by, and the tables that hold it."""

from datetime import UTC, datetime

from mcp.shared.auth import OAuthClientMetadata
from pydantic import AnyUrl
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.models.connected_app import (
    ConnectedAppAccess,
    ConnectedAppClient,
    ConnectedAppCredential,
    ConnectedAppGrant,
    ConnectedAppRegistration,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.models.execute_models import AllowedEffect

pytestmark = pytest.mark.unit

READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE


class TestConnectedAppScope:
    def test_the_closed_set_is_read_and_write(self) -> None:
        assert [scope.value for scope in ConnectedAppScope] == ["gaia:read", "gaia:write"]

    def test_a_grant_that_asks_for_nothing_still_reads(self) -> None:
        assert ConnectedAppScope.granted_by([]) == [READ]

    def test_read_alone_grants_read_only(self) -> None:
        assert ConnectedAppScope.granted_by([READ]) == [READ]

    def test_write_implies_read(self) -> None:
        assert ConnectedAppScope.granted_by([WRITE]) == [READ, WRITE]

    def test_asking_twice_grants_each_scope_once(self) -> None:
        asked = [WRITE, READ, WRITE]

        assert ConnectedAppScope.granted_by(asked) == [READ, WRITE]


class TestConnectedAppAccess:
    @pytest.mark.parametrize(
        ("scopes", "access"),
        [
            ([], ConnectedAppAccess.READ),
            ([READ], ConnectedAppAccess.READ),
            ([WRITE], ConnectedAppAccess.READ_WRITE),
            ([READ, WRITE], ConnectedAppAccess.READ_WRITE),
        ],
    )
    def test_write_anywhere_in_the_scopes_means_read_and_write(
        self, scopes: list[ConnectedAppScope], access: ConnectedAppAccess
    ) -> None:
        assert ConnectedAppAccess.of(scopes) is access

    def test_each_access_names_the_scopes_a_grant_holds_for_it(self) -> None:
        assert ConnectedAppAccess.READ.scopes == [READ]
        assert ConnectedAppAccess.READ_WRITE.scopes == [READ, WRITE]
        assert not ConnectedAppAccess.READ.can_write
        assert ConnectedAppAccess.READ_WRITE.can_write

    def test_only_read_and_write_access_lets_dispatch_run_a_write(self) -> None:
        assert ConnectedAppAccess.READ.effect is AllowedEffect.READ_ONLY
        assert ConnectedAppAccess.READ_WRITE.effect is AllowedEffect.READ_WRITE

    @pytest.mark.parametrize(
        ("live", "ceiling", "effective"),
        [
            (ConnectedAppAccess.READ_WRITE, ConnectedAppAccess.READ, ConnectedAppAccess.READ),
            (ConnectedAppAccess.READ, ConnectedAppAccess.READ_WRITE, ConnectedAppAccess.READ),
            (
                ConnectedAppAccess.READ_WRITE,
                ConnectedAppAccess.READ_WRITE,
                ConnectedAppAccess.READ_WRITE,
            ),
        ],
    )
    def test_capping_keeps_the_narrower_of_the_two(
        self, live: ConnectedAppAccess, ceiling: ConnectedAppAccess, effective: ConnectedAppAccess
    ) -> None:
        assert live.capped_by(ceiling) is effective


class TestConnectedAppRegistration:
    def test_an_https_client_id_is_a_metadata_document(self) -> None:
        assert (
            ConnectedAppRegistration.of("https://claude.ai/.well-known/oauth-client")
            is ConnectedAppRegistration.CIMD
        )

    @pytest.mark.parametrize(
        "client_id", ["7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f", "http://insecure.example/doc"]
    )
    def test_anything_else_was_registered_dynamically(self, client_id: str) -> None:
        assert ConnectedAppRegistration.of(client_id) is ConnectedAppRegistration.DCR


class TestConnectedAppRevokeReason:
    def test_an_app_can_end_its_own_grant(self) -> None:
        assert ConnectedAppRevokeReason("client") is ConnectedAppRevokeReason.CLIENT


class TestConnectedAppGrantTable:
    def test_its_enums_are_plain_varchars_so_a_new_member_needs_no_alter_type(self) -> None:
        ddl = str(CreateTable(ConnectedAppGrant.__table__).compile(dialect=postgresql.dialect()))

        assert "status VARCHAR(32) NOT NULL" in ddl
        assert "revoke_reason VARCHAR(32)," in ddl
        assert "CREATE TYPE" not in ddl

    def test_active_grants_are_indexed_by_client_for_the_prune_and_the_list(self) -> None:
        index = next(
            i
            for i in ConnectedAppGrant.__table__.indexes
            if i.name == "ix_connected_app_grants_client_active"
        )
        ddl = str(CreateIndex(index).compile(dialect=postgresql.dialect()))

        assert "(client_id)" in ddl
        assert "WHERE status = 'active'" in ddl


class TestConnectedAppCredentialTable:
    def test_a_device_credential_dies_with_its_grant_and_holds_no_plaintext_token(self) -> None:
        ddl = str(
            CreateTable(ConnectedAppCredential.__table__).compile(dialect=postgresql.dialect())
        )

        assert "FOREIGN KEY(grant_id) REFERENCES connected_app_grants (id) ON DELETE CASCADE" in ddl
        assert "status VARCHAR(32) NOT NULL" in ddl
        assert "refresh_token_hash VARCHAR(64) NOT NULL" in ddl
        assert "refresh_token " not in ddl

    def test_the_grant_holds_no_refresh_credential_of_its_own(self) -> None:
        assert "refresh_token_hash" not in ConnectedAppGrant.__table__.columns


class TestConnectedAppClientTable:
    def test_it_belongs_to_no_user(self) -> None:
        assert "user_id" not in ConnectedAppClient.__table__.columns

    def test_it_stores_a_secrets_hash_and_never_a_secret(self) -> None:
        columns = ConnectedAppClient.__table__.columns

        assert "client_secret" not in columns
        assert str(columns["client_secret_hash"].type) == "VARCHAR(64)"

    def test_the_metadata_column_stores_the_document_without_its_absent_fields(self) -> None:
        column = ConnectedAppClient.__table__.columns["client_metadata"].type
        metadata = OAuthClientMetadata(
            redirect_uris=[AnyUrl("https://app.example/callback")], client_name="Example"
        )

        stored = column.process_bind_param(metadata, postgresql.dialect())

        assert stored == {
            "redirect_uris": ["https://app.example/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "client_name": "Example",
        }
        assert column.process_result_value(stored, postgresql.dialect()) == metadata

    def test_a_row_knows_how_its_app_registered(self) -> None:
        now = datetime.now(UTC)
        row = ConnectedAppClient(
            client_id="https://claude.ai/.well-known/oauth-client",
            client_metadata=OAuthClientMetadata(redirect_uris=[AnyUrl("https://claude.ai/cb")]),
            client_id_issued_at=now,
            refreshed_at=now,
        )

        assert row.registration is ConnectedAppRegistration.CIMD


class TestScopeColumn:
    def test_a_row_without_scopes_reads_back_as_none(self) -> None:
        """SQLAlchemy hands the type None for a missing row, as in an outer join."""
        column = ConnectedAppGrant.__table__.columns["scopes"].type

        assert column.process_result_value(None, postgresql.dialect()) is None
