"""Unit tests for app.utils.auth_utils — WorkOS session authentication."""

from http import HTTPStatus
from http.cookies import SimpleCookie
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from starlette.requests import Request
from starlette.responses import Response
from workos.types.user_management import Impersonator as WorkOSImpersonator

from app.config.settings import settings
from app.constants.auth import (
    DEV_USER_HEADER,
    SESSION_HINT_COOKIE,
    WOS_SESSION_COOKIE,
)
from app.constants.http import INTERNAL_CALLER_HEADER
from app.models.hil_models import HILPreferences
from app.models.user_models import (
    Impersonator,
    OnboardingPhase,
    OnboardingSubdocument,
    UserDocument,
)
from app.utils import auth_utils
from app.utils.auth_utils import (
    authenticate_workos_session,
    build_user_context,
    carries_internal_token,
    load_user_context,
    resolve_bot_user,
    resolve_dev_bypass_user,
    with_local_onboarding_completed,
)
from app.utils.local_auth_utils import LOCAL_SESSION_COOKIE
from shared.py.ids import new_object_id
from tests.helpers import (
    UNKNOWN_USER_ID,
    present,
    session_hint_set_cookie,
    session_set_cookie,
    users_get,
)
from tests.user_document_factories import user_document_sample_values

# ---------------------------------------------------------------------------
# Patch targets
# ---------------------------------------------------------------------------

#: An owner id that names no GAIA user.
NOT_A_USER_ID = "system"

_PATCH_SETTINGS = "app.utils.auth_utils.settings"
_PATCH_USER_REPO = "app.utils.auth_utils.user_repository"
_PATCH_LOG = "app.utils.auth_utils.log"
_PATCH_WORKOS_CLIENT = "app.utils.auth_utils.get_async_workos_client"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_workos_user(
    email: str = "alice@example.com",
    first_name: str = "Alice",
    last_name: str = "Smith",
    user_id: str = "workos_user_123",
) -> MagicMock:
    """Create a mock WorkOS user object."""
    user = MagicMock()
    user.email = email
    user.first_name = first_name
    user.last_name = last_name
    user.id = user_id
    return user


def _make_auth_response(
    authenticated: bool = True,
    user: MagicMock | None = None,
    reason: str | None = None,
    impersonator: WorkOSImpersonator | None = None,
) -> MagicMock:
    """Create a mock authentication response."""
    response = MagicMock()
    response.authenticated = authenticated
    response.user = user
    response.reason = reason
    response.impersonator = impersonator
    return response


def _make_refresh_result(
    authenticated: bool = True,
    user: MagicMock | None = None,
    sealed_session: str | None = None,
    reason: str | None = None,
    impersonator: WorkOSImpersonator | None = None,
) -> SimpleNamespace:
    """Create a fake refresh result carrying exactly the attributes the production code reads."""
    return SimpleNamespace(
        authenticated=authenticated,
        user=user,
        sealed_session=sealed_session,
        reason=reason,
        impersonator=impersonator,
    )


def _make_session(
    auth_response: MagicMock,
    refresh_result: SimpleNamespace | None = None,
    refresh_side_effect: Exception | None = None,
) -> MagicMock:
    """Create a mock sealed session object."""
    session = MagicMock()
    # The shared signing-key cache is keyed by the session client's JWKS URL.
    session.user_management.get_jwks_url.return_value = (
        "https://api.workos.com/sso/jwks/client_test"
    )
    session.authenticate.return_value = auth_response
    if refresh_side_effect:
        session.refresh = AsyncMock(side_effect=refresh_side_effect)
    elif refresh_result is not None:
        session.refresh = AsyncMock(return_value=refresh_result)
    else:
        session.refresh = AsyncMock()
    return session


def _make_workos_client(session: MagicMock) -> MagicMock:
    """Create a mock AsyncWorkOSClient."""
    client = MagicMock()
    client.user_management.load_sealed_session = AsyncMock(return_value=session)
    return client


def _db_user_doc(
    email: str = "alice@example.com",
    user_id: str = "64abc123def4567890abcdef",
    name: str = "Alice Smith",
    timezone: str = "America/New_York",
) -> dict[str, Any]:
    """Create a mock user row."""
    return {
        "id": user_id,
        "email": email,
        "name": name,
        "timezone": timezone,
        "picture": "https://example.com/avatar.png",
    }


# ---------------------------------------------------------------------------
# authenticate_workos_session
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestAuthenticateWorkosSession:
    """Tests for authenticate_workos_session."""

    # -- Successful authentication (auth_response.authenticated=True) ------

    async def test_successful_auth_returns_user_info(self) -> None:
        """When authenticate() succeeds, return user_info dict with no new session token."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)
        db_doc = _db_user_doc()

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG):
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            user_info, new_session = await authenticate_workos_session(
                session_token="sealed_tok", workos_client=client
            )

        assert present(user_info).auth_provider == "workos"
        assert present(user_info).email == "alice@example.com"
        assert present(user_info).name == "Alice Smith"
        assert present(user_info).user_id == str(db_doc["id"])
        assert present(user_info).impersonator is None
        assert new_session is None

    async def test_an_impersonated_session_carries_its_impersonator(self) -> None:
        staff = WorkOSImpersonator(email="staff@heygaia.io", reason="Support ticket 42")
        auth_response = _make_auth_response(user=_make_workos_user(), impersonator=staff)
        client = _make_workos_client(_make_session(auth_response))

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG):
            mock_col.get_by_email = AsyncMock(
                return_value=UserDocument.model_validate(_db_user_doc())
            )
            user_info, _ = await authenticate_workos_session(
                session_token="sealed_tok", workos_client=client
            )

        assert present(user_info).impersonator == Impersonator(
            email="staff@heygaia.io", reason="Support ticket 42"
        )

    async def test_an_impersonated_session_keeps_its_impersonator_across_a_refresh(self) -> None:
        staff = WorkOSImpersonator(email="staff@heygaia.io", reason="Support ticket 42")
        refresh_result = _make_refresh_result(
            user=_make_workos_user(), sealed_session="rotated", impersonator=staff
        )
        session = _make_session(
            _make_auth_response(authenticated=False, reason="expired"),
            refresh_result=refresh_result,
        )
        client = _make_workos_client(session)

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG):
            mock_col.get_by_email = AsyncMock(
                return_value=UserDocument.model_validate(_db_user_doc())
            )
            user_info, new_session = await authenticate_workos_session(
                session_token="sealed_tok", workos_client=client
            )

        assert present(user_info).impersonator == Impersonator(
            email="staff@heygaia.io", reason="Support ticket 42"
        )
        assert new_session == "rotated"

    async def test_successful_auth_user_info_structure(self) -> None:
        """Verify the full structure of user_info: auth_provider, user_id, email, plus db fields."""
        workos_user = _make_workos_user(email="bob@test.io")
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)
        db_doc = _db_user_doc(
            email="bob@test.io",
            user_id="7ed79a86ee8093bc21fa46db",
            name="Bob Jones",
            timezone="Europe/London",
        )

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG):
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            user_info, _ = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert present(user_info).auth_provider == "workos"
        assert present(user_info).user_id == "7ed79a86ee8093bc21fa46db"
        assert present(user_info).email == "bob@test.io"
        assert present(user_info).name == "Bob Jones"
        assert present(user_info).timezone == "Europe/London"
        assert present(user_info).picture == "https://example.com/avatar.png"

    # -- Auth fails, refresh succeeds --------------------------------------

    async def test_auth_fails_refresh_succeeds(self) -> None:
        """When authenticate() fails but refresh() succeeds, return user_info with new session."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=False, reason="expired")
        refresh_result = _make_refresh_result(
            authenticated=True,
            user=workos_user,
            sealed_session="new_sealed_session_token",
        )
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)
        db_doc = _db_user_doc()

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_SETTINGS) as mock_settings,
        ):
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass_32chars_long_enough"  # NOSONAR  # pragma: allowlist secret
            )
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            user_info, new_session = await authenticate_workos_session(
                session_token="old_tok", workos_client=client
            )

        assert present(user_info).auth_provider == "workos"
        assert present(user_info).email == "alice@example.com"
        assert new_session == "new_sealed_session_token"

    # -- Auth fails, refresh also fails ------------------------------------

    async def test_auth_fails_refresh_not_authenticated(self) -> None:
        """When both authenticate() and refresh() fail, return ({}, None)."""
        auth_response = _make_auth_response(authenticated=False, reason="expired")
        refresh_result = _make_refresh_result(authenticated=False, reason="refresh_token_expired")
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with patch(_PATCH_LOG), patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session is None

    # -- Auth fails, refresh raises exception ------------------------------

    async def test_auth_fails_refresh_raises_exception(self) -> None:
        """When refresh() raises an exception, return ({}, None)."""
        auth_response = _make_auth_response(authenticated=False)
        session = _make_session(auth_response, refresh_side_effect=RuntimeError("network error"))
        client = _make_workos_client(session)

        with patch(_PATCH_LOG), patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session is None

    # -- Refresh result has no __dict__ ------------------------------------

    # -- workos_user is None after auth ------------------------------------

    async def test_workos_user_none_after_successful_auth(self) -> None:
        """When auth succeeds but user is None, return ({}, new_session=None)."""
        auth_response = _make_auth_response(authenticated=True, user=None)
        session = _make_session(auth_response)
        client = _make_workos_client(session)

        with patch(_PATCH_LOG) as mock_log:
            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session is None
        mock_log.error.assert_called_once_with("[AGENT] Invalid user data from WorkOS")

    async def test_workos_user_none_after_refresh(self) -> None:
        """When refresh succeeds but user is None in refresh dict, return ({}, new_session)."""
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(
            authenticated=True,
            user=None,
            sealed_session="refreshed_session_tok",
        )
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session == "refreshed_session_tok"
        mock_log.error.assert_any_call(
            "[AGENT] Refresh successful but no user data in refresh result"
        )

    # -- User not found in database ----------------------------------------

    async def test_user_not_found_in_database(self) -> None:
        """When user authenticates but is not in the database, return ({}, new_session)."""
        workos_user = _make_workos_user(email="unknown@example.com")
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG) as mock_log:
            mock_col.get_by_email = AsyncMock(return_value=None)

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session is None
        mock_log.warning.assert_called_once()
        assert "user_email" not in mock_log.warning.call_args.kwargs

    async def test_user_not_found_after_refresh(self) -> None:
        """When user refreshes but is not in the database, return ({}, new_session)."""
        workos_user = _make_workos_user(email="ghost@example.com")
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(
            authenticated=True,
            user=workos_user,
            sealed_session="refreshed_tok",
        )
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_SETTINGS) as mock_settings,
        ):
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )
            mock_col.get_by_email = AsyncMock(return_value=None)

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session == "refreshed_tok"

    # -- Overall exception -------------------------------------------------

    async def test_overall_exception_returns_empty(self) -> None:
        """When load_sealed_session raises, return ({}, None)."""
        client = MagicMock()
        client.user_management.load_sealed_session = AsyncMock(
            side_effect=Exception("connection refused")
        )

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session is None
        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["error"] == "connection refused"

    async def test_exception_during_session_authenticate(self) -> None:
        """When session.authenticate() raises, caught by outer try/except -> ({}, None)."""
        session = _make_session(MagicMock())
        session.authenticate.side_effect = RuntimeError("corrupt session")
        client = _make_workos_client(session)

        with patch(_PATCH_LOG), patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        session.authenticate.assert_called_once_with()
        assert user_info is None
        assert new_session is None

    # -- Database query exception ------------------------------------------

    async def test_db_exception_returns_empty_with_new_session(self) -> None:
        """When the user lookup raises, return ({}, new_session)."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG) as mock_log:
            mock_col.get_by_email = AsyncMock(side_effect=Exception("database connection lost"))

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session is None
        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["error"] == "database connection lost"

    async def test_db_exception_after_refresh_preserves_new_session(self) -> None:
        """When DB query fails after a refresh, return ({}, new_session) preserving the refreshed token."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(
            authenticated=True,
            user=workos_user,
            sealed_session="fresh_tok",
        )
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_SETTINGS) as mock_settings,
        ):
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )
            mock_col.get_by_email = AsyncMock(side_effect=Exception("timeout"))

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session == "fresh_tok"

    # -- Provided workos_client vs creating new one ------------------------

    async def test_uses_provided_workos_client(self) -> None:
        """When a workos_client is provided, it is used instead of creating a new one."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)
        db_doc = _db_user_doc()

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_WORKOS_CLIENT) as mock_cls,
        ):
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            await authenticate_workos_session(session_token="tok", workos_client=client)

        mock_cls.assert_not_called()
        client.user_management.load_sealed_session.assert_awaited_once()

    async def test_uses_the_shared_workos_client_when_none_provided(self) -> None:
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        db_doc = _db_user_doc()
        mock_client = _make_workos_client(session)

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_WORKOS_CLIENT, return_value=mock_client) as get_client,
        ):
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            await authenticate_workos_session(session_token="tok", workos_client=None)

        get_client.assert_called_once_with()
        mock_client.user_management.load_sealed_session.assert_awaited_once()

    # -- Verify correct user lookup --------------------------------------

    async def test_looks_up_user_by_email(self) -> None:
        """Verify that the user repository get_by_email is called with the user's email."""
        workos_user = _make_workos_user(email="query@test.com")
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG):
            mock_col.get_by_email = AsyncMock(return_value=None)

            await authenticate_workos_session(session_token="tok", workos_client=client)

        mock_col.get_by_email.assert_awaited_once_with("query@test.com")

    # -- user_info merges db data with auth_provider and user_id -----------

    async def test_user_info_carries_the_declared_db_fields_only(self) -> None:
        """An undeclared historical key on the row does not reach user_info (closed model)."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)
        db_doc = {
            "id": "65131a9a76f64e96968e98db",
            "email": "alice@example.com",
            "name": "Alice Smith",
            "timezone": "UTC",
            "picture": None,
            "custom_field": "custom_value",
            "hil_preferences": {"mode": "auto"},
        }

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG):
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            user_info, _ = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is not None
        assert user_info.hil_preferences == HILPreferences(mode="auto")
        assert user_info.user_id == "65131a9a76f64e96968e98db"
        assert user_info.picture is None
        assert "custom_field" not in user_info.model_dump()

    # -- Refresh result edge cases -----------------------------------------

    async def test_refresh_result_without_a_user(self) -> None:
        """A refresh that authenticated but carries no user yields (None, new_session)."""
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(
            authenticated=True, user=None, sealed_session="some_session"
        )

        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert user_info is None
        assert new_session == "some_session"
        mock_log.error.assert_called_once_with(
            "[AGENT] Refresh successful but no user data in refresh result"
        )

    async def test_refresh_result_without_a_sealed_session(self) -> None:
        """A refresh carrying a user but no sealed_session yields new_session None."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(authenticated=True, user=workos_user)

        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)
        db_doc = _db_user_doc()

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_SETTINGS) as mock_settings,
        ):
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            user_info, new_session = await authenticate_workos_session(
                session_token="tok", workos_client=client
            )

        assert present(user_info).email == "alice@example.com"
        assert new_session is None

    # -- Verify logging calls ----------------------------------------------

    async def test_log_set_called_with_auth_context(self) -> None:
        """Verify log.set records the auth provider without logging the user's email."""
        workos_user = _make_workos_user(email="logged@example.com")
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)
        db_doc = _db_user_doc(email="logged@example.com")

        with patch(_PATCH_USER_REPO) as mock_col, patch(_PATCH_LOG) as mock_log:
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            await authenticate_workos_session(session_token="tok", workos_client=client)

        mock_log.set.assert_called_once_with(auth_provider="workos")

    async def test_refresh_failure_logs_warning_with_reason(self) -> None:
        """When refresh fails, log.warning includes the reason."""
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(authenticated=False, reason="session_revoked")
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            await authenticate_workos_session(session_token="tok", workos_client=client)

        mock_log.warning.assert_called_once()
        assert mock_log.warning.call_args.kwargs["reason"] == "session_revoked"

    async def test_refresh_exception_logs_error(self) -> None:
        """When refresh raises, log.error includes the exception message."""
        auth_response = _make_auth_response(authenticated=False)
        session = _make_session(auth_response, refresh_side_effect=ValueError("bad token format"))
        client = _make_workos_client(session)

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "cookie_pass"  # NOSONAR  # pragma: allowlist secret
            )

            await authenticate_workos_session(session_token="tok", workos_client=client)

        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["error"] == "bad token format"
        assert mock_log.error.call_args.kwargs["error_type"] == "ValueError"

    # -- Arguments forwarded correctly -------------------------------------

    async def test_cookie_password_forwarded_to_refresh(self) -> None:
        """Verify that settings.WORKOS_COOKIE_PASSWORD is passed to session.refresh()."""
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(authenticated=False, reason="expired")
        session = _make_session(auth_response, refresh_result=refresh_result)
        client = _make_workos_client(session)

        with patch(_PATCH_LOG), patch(_PATCH_SETTINGS) as mock_settings:
            mock_settings.WORKOS_COOKIE_PASSWORD = (
                "my_secret_cookie_pw"  # NOSONAR  # pragma: allowlist secret
            )

            await authenticate_workos_session(session_token="tok", workos_client=client)

        session.refresh.assert_awaited_once_with(
            cookie_password="my_secret_cookie_pw"  # pragma: allowlist secret
        )  # NOSONAR

    async def test_sealed_session_and_cookie_password_forwarded(self) -> None:
        """Verify correct args passed to load_sealed_session."""
        workos_user = _make_workos_user()
        auth_response = _make_auth_response(authenticated=True, user=workos_user)
        session = _make_session(auth_response)
        client = _make_workos_client(session)
        db_doc = _db_user_doc()

        with (
            patch(_PATCH_USER_REPO) as mock_col,
            patch(_PATCH_LOG),
            patch(_PATCH_SETTINGS) as mock_settings,
        ):
            mock_settings.WORKOS_COOKIE_PASSWORD = "pw_123"  # NOSONAR  # pragma: allowlist secret
            mock_col.get_by_email = AsyncMock(return_value=UserDocument.model_validate(db_doc))

            await authenticate_workos_session(session_token="my_sealed_token", workos_client=client)

        client.user_management.load_sealed_session.assert_awaited_once_with(
            sealed_session="my_sealed_token",
            cookie_password="pw_123",  # pragma: allowlist secret
        )


# ---------------------------------------------------------------------------
# with_local_onboarding_completed — the ONE AUTH_MODE=local synthesis policy
# ---------------------------------------------------------------------------


class TestLocalOnboardingSynthesis:
    """Pin the one AUTH_MODE=local synthesis policy shared by two readers.

    The F8 contract: build_user_context and onboarding_service must agree, so
    under AUTH_MODE=local BOTH report completed=True regardless of stored state —
    self-host has no pipeline that could produce a meaningful False.
    """

    def test_local_forces_completed_over_stored_false(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Force-override a stored False so local admins reach chat; setdefault honored it."""
        monkeypatch.setattr(settings, "AUTH_MODE", "local")

        result = with_local_onboarding_completed(OnboardingSubdocument(completed=False))

        assert result is not None
        assert result.completed is True

    def test_local_synthesizes_when_nothing_stored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Report completed for a self-host user with no onboarding subdoc."""
        monkeypatch.setattr(settings, "AUTH_MODE", "local")

        result = with_local_onboarding_completed(OnboardingSubdocument())

        assert result is not None
        assert result.completed is True
        assert result.phase is OnboardingPhase.COMPLETED

    def test_local_preserves_stored_phase_and_fields(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "AUTH_MODE", "local")
        stored = OnboardingSubdocument(
            completed=False, phase=OnboardingPhase.PERSONALIZATION_PENDING
        )

        result = with_local_onboarding_completed(stored)

        assert result is not None
        assert result.completed is True  # forced…
        assert result.phase is OnboardingPhase.PERSONALIZATION_PENDING  # …stored phase kept
        # Read-only synthesis: the caller's subdoc is never mutated.
        assert stored.completed is False

    def test_workos_returns_stored_state_untouched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        stored = OnboardingSubdocument(completed=False)

        result = with_local_onboarding_completed(stored)

        # Same object: hosted reads stored state verbatim, and synthesis never
        # writes back to the database.
        assert result is stored


class TestBuildUserContextLocalOnboarding:
    """build_user_context applies the same synthesis to request.state.user."""

    def test_local_reports_completed_regardless_of_stored_state(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "AUTH_MODE", "local")
        user_doc = UserDocument.model_validate(
            {"id": "bb82030dbc2bcaba32a90bf2", "email": "a@b.c", "onboarding": {"completed": False}}
        )

        context = build_user_context(user_doc, auth_provider="local")

        assert context.onboarding is not None
        assert context.onboarding.completed is True

    def test_workos_stays_byte_for_byte(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Hosted deployments are untouched: stored False stays False."""
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        user_doc = UserDocument.model_validate(
            {"id": "bb82030dbc2bcaba32a90bf2", "email": "a@b.c", "onboarding": {"completed": False}}
        )

        context = build_user_context(user_doc, auth_provider="workos")

        assert context.onboarding is not None
        assert context.onboarding.completed is False


# ---------------------------------------------------------------------------
# build_user_context / resolve_bot_user / load_user_context
# ---------------------------------------------------------------------------


def _every_field_document() -> tuple[UserDocument, dict[str, object]]:
    """Return a document with a distinct non-default value in every declared field."""
    values = user_document_sample_values()
    return UserDocument.model_validate({"id": "64abc123def4567890abcdef", **values}), values


class TestBuildUserContext:
    def test_every_document_field_is_copied_verbatim(self) -> None:
        doc, values = _every_field_document()

        user = build_user_context(doc, auth_provider="workos")

        assert user.user_id == "64abc123def4567890abcdef"
        assert user.auth_provider == "workos"
        for name, value in values.items():
            assert getattr(user, name) == value, name

    def test_a_plain_session_sets_no_path_flag(self) -> None:
        doc, _ = _every_field_document()

        user = build_user_context(doc, auth_provider="workos")

        assert (user.impersonated, user.bot_authenticated, user.dev_bypass) == (False, False, False)

    @pytest.mark.parametrize("flag", ["impersonated", "bot_authenticated", "dev_bypass"])
    def test_each_path_flag_is_carried_alone(self, flag: str) -> None:
        doc, _ = _every_field_document()

        user = build_user_context(
            doc,
            auth_provider="workos",
            impersonated=flag == "impersonated",
            bot_authenticated=flag == "bot_authenticated",
            dev_bypass=flag == "dev_bypass",
        )

        flags = {
            "impersonated": user.impersonated,
            "bot_authenticated": user.bot_authenticated,
            "dev_bypass": user.dev_bypass,
        }
        assert flags == {name: name == flag for name in flags}


@pytest.mark.asyncio
class TestResolveBotUser:
    async def test_a_linked_account_is_a_bot_authenticated_context(self) -> None:
        doc, _ = _every_field_document()
        with patch(_PATCH_USER_REPO) as repo:
            repo.get_by_platform_id = AsyncMock(
                return_value=doc.model_copy(update={"deletion": None})
            )

            user = await resolve_bot_user("telegram", "tg-1")

        repo.get_by_platform_id.assert_awaited_once_with("telegram", "tg-1")
        assert user is not None
        assert user.user_id == doc.id
        assert user.auth_provider == "bot:telegram"
        assert (user.bot_authenticated, user.impersonated, user.dev_bypass) == (True, False, False)

    async def test_an_unlinked_account_is_none(self) -> None:
        with patch(_PATCH_USER_REPO) as repo:
            repo.get_by_platform_id = AsyncMock(return_value=None)

            assert await resolve_bot_user("telegram", "tg-1") is None


@pytest.mark.asyncio
class TestResolveDevBypassUser:
    """Precedence: X-Dev-User header, then the dev_bypass_user cookie, then the configured default."""

    @staticmethod
    async def _resolve(
        headers: dict[str, str], cookies: dict[str, str], default: str | None
    ) -> str:
        doc, _ = _every_field_document()
        raw_headers = [(name.lower().encode(), value.encode()) for name, value in headers.items()]
        if cookies:
            cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
            raw_headers.append((b"cookie", cookie.encode()))
        connection = Request({"type": "http", "headers": raw_headers})
        with patch(_PATCH_SETTINGS) as mock_settings, patch(_PATCH_USER_REPO) as repo:
            mock_settings.DEV_AUTH_BYPASS_EMAIL = default
            repo.get_by_email = AsyncMock(return_value=doc)

            email, user = await resolve_dev_bypass_user(connection)

        repo.get_by_email.assert_awaited_once_with(email)
        assert user is doc
        return email

    async def test_the_header_outranks_the_cookie_and_the_default(self) -> None:
        email = await self._resolve(
            {DEV_USER_HEADER: "header@example.com"},
            {"dev_bypass_user": "cookie@example.com"},
            "default@example.com",
        )

        assert email == "header@example.com"

    async def test_the_cookie_outranks_the_default(self) -> None:
        email = await self._resolve({}, {"dev_bypass_user": "cookie@example.com"}, "default@e.com")

        assert email == "cookie@example.com"

    async def test_the_configured_default_is_the_last_resort(self) -> None:
        email = await self._resolve({}, {}, "default@example.com")

        assert email == "default@example.com"

    async def test_nothing_configured_resolves_to_the_empty_email(self) -> None:
        assert await self._resolve({}, {}, None) == ""


@pytest.mark.asyncio
class TestLoadUserContext:
    async def test_a_known_user_is_a_context_no_auth_path_produced(self) -> None:
        doc, values = _every_field_document()
        with patch(_PATCH_USER_REPO) as repo:
            repo.get = AsyncMock(return_value=doc)

            user = await load_user_context(doc.id)

        repo.get.assert_awaited_once_with(doc.id)
        assert user is not None
        assert user.user_id == doc.id
        assert user.auth_provider is None
        assert user.timezone == values["timezone"]
        assert (user.impersonated, user.bot_authenticated, user.dev_bypass) == (False, False, False)

    async def test_an_unknown_user_is_none(self) -> None:
        with patch(_PATCH_USER_REPO) as repo:
            repo.get = AsyncMock(return_value=None)

            assert await load_user_context(new_object_id()) is None

    @pytest.mark.regression
    @pytest.mark.parametrize("user_id", [NOT_A_USER_ID, "", "user-1"])
    async def test_an_id_that_is_not_an_object_id_is_no_user(self, user_id: str) -> None:
        """Regression: "system" leaked an invalid ObjectId error, and a background run swallowed it."""
        with patch(f"{_PATCH_USER_REPO}.get", new=users_get):
            assert await load_user_context(user_id) is None


@pytest.mark.asyncio
class TestRequireOwner:
    @pytest.mark.regression
    async def test_the_template_owner_is_refused(self) -> None:
        with (
            patch(f"{_PATCH_USER_REPO}.get", new=users_get),
            pytest.raises(auth_utils.OwnerNotFoundError) as refused,
        ):
            await auth_utils.require_owner(NOT_A_USER_ID)

        assert refused.value.status_code == HTTPStatus.FORBIDDEN
        assert refused.value.to_dict() == {
            "message": "The owner is not a GAIA user",
            "why": "only a user may own a todo or workflow or have an agent act for them; "
            "the template owner owns templates and never acts",
            "code": "owner_not_a_user",
            "owner_id": NOT_A_USER_ID,
        }

    async def test_an_object_id_with_no_user_row_is_refused(self) -> None:
        with (
            patch(f"{_PATCH_USER_REPO}.get", new=users_get),
            pytest.raises(auth_utils.OwnerNotFoundError),
        ):
            await auth_utils.require_owner(UNKNOWN_USER_ID)

    async def test_a_real_user_is_their_context(self) -> None:
        doc, _values = _every_field_document()
        with patch(_PATCH_USER_REPO) as repo:
            repo.get = AsyncMock(return_value=doc)

            owner = await auth_utils.require_owner(doc.id)

        assert owner.user_id == doc.id


@pytest.mark.asyncio
class TestAuthenticateWorkosSessionFailureLogs:
    async def test_a_refresh_that_fails_logs_its_reason(self) -> None:
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(authenticated=False, reason="invalid_grant")
        client = _make_workos_client(_make_session(auth_response, refresh_result=refresh_result))

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS):
            result = await authenticate_workos_session(session_token="tok", workos_client=client)

        assert result == (None, None)
        mock_log.warning.assert_called_once_with(
            "[AGENT] Authentication failed even after refresh with reason",
            reason="invalid_grant",
        )

    async def test_a_user_lookup_error_is_logged_and_keeps_the_rotated_session(self) -> None:
        auth_response = _make_auth_response(authenticated=False)
        refresh_result = _make_refresh_result(
            authenticated=True, user=_make_workos_user(), sealed_session="rotated"
        )
        client = _make_workos_client(_make_session(auth_response, refresh_result=refresh_result))

        with patch(_PATCH_USER_REPO) as repo, patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS):
            repo.get_by_email = AsyncMock(side_effect=RuntimeError("database down"))

            result = await authenticate_workos_session(session_token="tok", workos_client=client)

        assert result == (None, "rotated")
        mock_log.error.assert_called_once_with(
            "[AGENT] Error processing user data",
            error="database down",
            error_type="RuntimeError",
        )

    async def test_a_workos_failure_is_logged_with_its_type(self) -> None:
        client = MagicMock()
        client.user_management.load_sealed_session = AsyncMock(side_effect=ValueError("bad seal"))

        with patch(_PATCH_LOG) as mock_log, patch(_PATCH_SETTINGS):
            result = await authenticate_workos_session(session_token="tok", workos_client=client)

        assert result == (None, None)
        mock_log.error.assert_called_once_with(
            "[AGENT] Error in authenticate_workos_session",
            error="bad seal",
            error_type="ValueError",
        )


def _connection(scheme: str, forwarded_proto: str | None = None) -> Request:
    headers = [] if forwarded_proto is None else [(b"x-forwarded-proto", forwarded_proto.encode())]
    return Request(
        {"type": "http", "scheme": scheme, "path": "/", "headers": headers, "server": ("t", 80)}
    )


class TestSessionCookieSecure:
    @pytest.mark.parametrize(
        ("scheme", "forwarded", "secure"),
        [
            ("http", None, False),
            ("https", None, True),
            ("http", "https", True),
            ("http", "https, http", True),
            ("http", "http, https", False),
        ],
        ids=["plain-http", "direct-https", "proxied-https", "first-hop-https", "first-hop-http"],
    )
    def test_off_gaia_cloud_it_follows_the_callers_real_transport(
        self, monkeypatch: pytest.MonkeyPatch, scheme: str, forwarded: str | None, secure: bool
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "AUTH_MODE", "local")

        assert auth_utils.session_cookie_secure(_connection(scheme, forwarded)) is secure

    def test_gaia_cloud_is_always_secure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")

        assert auth_utils.session_cookie_secure(_connection("http")) is True


HOSTED_API = "https://api.heygaia.io"
HOSTED_WEB = "https://heygaia.io"


class TestSessionHintCookieDomain:
    @pytest.mark.parametrize(
        ("api_url", "web_url", "domain"),
        [
            (HOSTED_API, HOSTED_WEB, ".heygaia.io"),
            ("https://api.example.com", "https://app.example.com", ".example.com"),
            ("https://api.example.co.uk", "https://example.co.uk", ".example.co.uk"),
            ("https://gaia.example.com", "https://gaia.example.com", None),
            ("http://localhost:8000", "http://localhost:3000", None),
            ("http://192.168.1.4:8000", "http://192.168.1.4:3000", None),
            ("https://api.example.com", "https://example.org", None),
            ("https://api.github.io", "https://web.github.io", None),
            ("", HOSTED_WEB, None),
            (HOSTED_API, "", None),
        ],
        ids=[
            "hosted",
            "sibling-subdomains",
            "multi-label-suffix",
            "selfhost-same-host",
            "localhost",
            "lan-ip",
            "unrelated-sites",
            "private-public-suffix",
            "no-api-url",
            "no-web-url",
        ],
    )
    def test_it_is_the_site_web_and_api_share_else_host_only(
        self, api_url: str, web_url: str, domain: str | None
    ) -> None:
        assert auth_utils.session_hint_cookie_domain(api_url, web_url) == domain


@pytest.fixture
def _hosted_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "HOST", HOSTED_API)
    monkeypatch.setattr(settings, "FRONTEND_URL", HOSTED_WEB)


@pytest.mark.usefixtures("_hosted_urls")
class TestSetSessionCookie:
    @pytest.mark.parametrize("name", [WOS_SESSION_COOKIE, LOCAL_SESSION_COOKIE])
    @pytest.mark.parametrize(("scheme", "secure"), [("http", False), ("https", True)])
    def test_it_sets_the_session_and_its_readable_hint_with_the_same_lifetime(
        self, monkeypatch: pytest.MonkeyPatch, name: str, scheme: str, secure: bool
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "AUTH_MODE", "local")
        response = Response()

        auth_utils.set_session_cookie(
            response, _connection(scheme), name=name, value="sealed.tok", max_age=3600
        )

        assert response.headers.getlist("set-cookie") == [
            session_set_cookie(name, "sealed.tok", 3600, secure=secure),
            session_hint_set_cookie(3600, secure=secure, domain=".heygaia.io"),
        ]


@pytest.mark.usefixtures("_hosted_urls")
class TestClearSessionCookie:
    @pytest.mark.parametrize("name", [WOS_SESSION_COOKIE, LOCAL_SESSION_COOKIE])
    def test_it_expires_the_session_and_the_hint_on_the_domain_it_was_set_on(
        self, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        response = Response()

        auth_utils.clear_session_cookie(response, _connection("https"), name=name)

        session, hint = (SimpleCookie(h) for h in response.headers.getlist("set-cookie"))
        expired_session, expired_hint = session[name], hint[SESSION_HINT_COOKIE]
        assert (expired_session.value, expired_session["max-age"]) == ("", "0")
        assert (expired_session["httponly"], expired_session["secure"]) == (True, True)
        assert (expired_hint.value, expired_hint["max-age"]) == ("", "0")
        assert expired_hint["domain"] == ".heygaia.io"
        assert (expired_hint["path"], expired_hint["samesite"]) == ("/", "lax")
        assert (expired_hint["httponly"], expired_hint["secure"]) == ("", True)

    @pytest.mark.parametrize(("scheme", "secure"), [("http", False), ("https", True)])
    def test_the_hint_is_expired_secure_exactly_when_the_request_is(
        self, monkeypatch: pytest.MonkeyPatch, scheme: str, secure: bool
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "AUTH_MODE", "local")
        response = Response()

        auth_utils.clear_session_cookie(response, _connection(scheme), name=LOCAL_SESSION_COOKIE)

        _, hint = (SimpleCookie(h) for h in response.headers.getlist("set-cookie"))
        assert hint[SESSION_HINT_COOKIE]["secure"] == (True if secure else "")


def _presenting(token: str | None) -> Request:
    headers = [] if token is None else [(INTERNAL_CALLER_HEADER.lower().encode(), token.encode())]
    return Request({"type": "http", "path": "/", "headers": headers})


class TestCarriesInternalToken:
    @pytest.fixture(autouse=True)
    def _tokens(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "INTERNAL_API_TOKEN", "current-token")
        monkeypatch.setattr(settings, "INTERNAL_API_TOKEN_PREVIOUS", "previous-token")

    @pytest.mark.parametrize(
        ("presented", "admitted"),
        [
            ("current-token", True),
            ("previous-token", True),
            ("current-token-and-more", False),
            ("another-token", False),
            ("", False),
            (None, False),
        ],
    )
    def test_only_the_current_or_the_rotating_out_token_is_admitted(
        self, presented: str | None, admitted: bool
    ) -> None:
        assert carries_internal_token(_presenting(presented)) is admitted

    @pytest.mark.parametrize("unset", [None, ""])
    def test_an_unset_token_admits_nothing_not_even_an_empty_header(
        self, monkeypatch: pytest.MonkeyPatch, unset: str | None
    ) -> None:
        monkeypatch.setattr(settings, "INTERNAL_API_TOKEN", unset)
        monkeypatch.setattr(settings, "INTERNAL_API_TOKEN_PREVIOUS", unset)

        assert carries_internal_token(_presenting("")) is False
        assert carries_internal_token(_presenting("current-token")) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("passwords", [[None], ["cookie-secret", None]], ids=["load", "refresh"])
async def test_a_session_without_a_cookie_password_is_refused_naming_it(
    passwords: list[str | None],
) -> None:
    session = _make_session(_make_auth_response(authenticated=False, reason="expired"))

    with patch(_PATCH_LOG) as log, patch(_PATCH_SETTINGS) as mock_settings:
        type(mock_settings).WORKOS_COOKIE_PASSWORD = PropertyMock(side_effect=passwords)
        result = await authenticate_workos_session(
            session_token="tok", workos_client=_make_workos_client(session)
        )

    assert result == (None, None)
    assert log.error.call_args.kwargs["error"] == "WORKOS_COOKIE_PASSWORD is not set"
