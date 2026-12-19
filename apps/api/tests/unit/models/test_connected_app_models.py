"""Unit tests for app.models.connected_app_models: a grant's revocation and what an access lets dispatch run."""

from datetime import UTC, datetime

from pydantic import ValidationError
import pytest

from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.models.execute_models import AllowedEffect

AT = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
_HALF_RECORDED = "a revoked grant records when and why, and only a revoked grant does"


def _grant(**fields: object) -> ConnectedAppGrantDocument:
    return ConnectedAppGrantDocument.model_validate(
        {
            "user_id": "u",
            "client_id": "c",
            "scopes": [ConnectedAppScope.READ],
            "last_seen_at": AT,
            **fields,
        }
    )


@pytest.mark.unit
class TestRevocationIsWhole:
    def test_an_active_grant_records_no_revocation(self) -> None:
        assert _grant().status is ConnectedAppGrantStatus.ACTIVE

    def test_a_revoked_grant_records_when_and_why(self) -> None:
        grant = _grant(
            status=ConnectedAppGrantStatus.REVOKED,
            revoked_at=AT,
            revoke_reason=ConnectedAppRevokeReason.USER,
        )

        assert not grant.is_active

    @pytest.mark.parametrize(
        "fields",
        [
            {"status": ConnectedAppGrantStatus.REVOKED},
            {"status": ConnectedAppGrantStatus.REVOKED, "revoked_at": AT},
            {"status": ConnectedAppGrantStatus.REVOKED, "revoke_reason": "user"},
            {"revoked_at": AT, "revoke_reason": "user"},
            {"revoked_at": AT},
            {"revoke_reason": "user"},
        ],
        ids=[
            "no_when_or_why",
            "no_why",
            "no_when",
            "active_with_both",
            "active_with_when",
            "active_with_why",
        ],
    )
    def test_a_half_recorded_revocation_is_refused(self, fields: dict[str, object]) -> None:
        with pytest.raises(
            ValidationError, match=rf"Value error, {_HALF_RECORDED} \[type=value_error"
        ):
            _grant(**fields)


@pytest.mark.unit
class TestScopeOrder:
    def test_scopes_are_held_in_scope_order_whatever_order_they_arrive_in(self) -> None:
        grant = _grant(scopes=[ConnectedAppScope.WRITE, ConnectedAppScope.READ])

        assert grant.scopes == [ConnectedAppScope.READ, ConnectedAppScope.WRITE]


@pytest.mark.unit
def test_only_read_and_write_access_lets_dispatch_run_a_write() -> None:
    assert ConnectedAppAccess.READ.effect is AllowedEffect.READ_ONLY
    assert ConnectedAppAccess.READ_WRITE.effect is AllowedEffect.READ_WRITE
