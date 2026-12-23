"""Regression tests for custom_crud._build_oauth_result log level.

A user-added custom MCP server whose external OAuth server rejects our Dynamic
Client Registration (e.g. 400 "redirect_uri host not in the allowed list") is a
remote-server policy, not a GAIA fault. The failure is already returned to the
user as a failed connection they can retry, so it must be logged at WARNING —
logging it at ERROR forwards it to Sentry (app/config/sentry.py sink forwards
ERROR+) and pages it as a High bug, which is the noise this guards against.
An internal failure (a bare ValueError, a KeyError) must stay ERROR-level.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.helpers import present

from app.services.integrations.custom_crud import _build_oauth_result
from app.services.mcp.mcp_errors import DCRRegistrationError

INTEGRATION_ID = "89d43eae-d6b4-4bfa-aa9a-90b971af8c03"


@pytest.mark.asyncio
async def test_build_oauth_result_logs_dcr_rejection_as_warning_not_error() -> None:
    """An identified remote DCR rejection is surfaced to the user and warned, not errored."""
    mcp_client = MagicMock()
    build_url = AsyncMock(
        side_effect=DCRRegistrationError(
            "Dynamic Client Registration failed: Registration failed: 400 "
            '{"error":"invalid_request","error_description":"Invalid redirect_uri: '
            "redirect_uri host 'api.heygaia.io' is not in the allowed list\"}"
        )
    )

    with (
        patch("app.services.integrations.custom_crud.build_oauth_auth_url", build_url),
        patch("app.services.integrations.custom_crud.log") as mock_log,
    ):
        result = await _build_oauth_result(mcp_client, INTEGRATION_ID)

    # The failure is surfaced to the caller, not swallowed.
    assert result.status == "failed"
    assert "discovery failed" in (result.error or "")

    # It must NOT reach Sentry as an ERROR — warn instead.
    mock_log.error.assert_not_called()
    mock_log.warning.assert_called_once()
    args, kwargs = mock_log.warning.call_args
    assert "OAuth discovery failed" in args[0]
    assert "allowed list" in kwargs["error"]
    assert kwargs["integration_id"] == INTEGRATION_ID
    assert kwargs["error_type"] == "DCRRegistrationError"
    # The callback redirect_uri and the post-auth redirect_path are passed through.
    call_args, call_kwargs = present(build_url.await_args)
    assert call_args == (mcp_client.token_store,)
    assert call_kwargs["redirect_path"] == "/integrations"
    assert call_kwargs["redirect_uri"].endswith("/api/v1/mcp/oauth/callback")


@pytest.mark.asyncio
async def test_build_oauth_result_logs_bare_value_error_as_error() -> None:
    """A bare ValueError (e.g. integration-resolution failure) stays ERROR, not warn."""
    mcp_client = MagicMock()
    build_url = AsyncMock(side_effect=ValueError("Integration foo not found"))

    with (
        patch("app.services.integrations.custom_crud.build_oauth_auth_url", build_url),
        patch("app.services.integrations.custom_crud.log") as mock_log,
    ):
        result = await _build_oauth_result(mcp_client, INTEGRATION_ID)

    assert result.status == "failed"
    assert result.error == "OAuth required but discovery failed: Integration foo not found"
    mock_log.warning.assert_not_called()
    mock_log.error.assert_called_once()
    args, kwargs = mock_log.error.call_args
    assert "OAuth discovery failed unexpectedly" in args[0]
    assert "not found" in kwargs["error"]
    assert kwargs["integration_id"] == INTEGRATION_ID
    assert kwargs["error_type"] == "ValueError"


@pytest.mark.asyncio
async def test_build_oauth_result_logs_unexpected_failure_as_error() -> None:
    """An unexpected internal failure keeps error-level monitoring, not warn."""
    mcp_client = MagicMock()
    # A KeyError is not an expected external OAuth rejection; it signals a GAIA
    # bug that would silently block OAuth if downgraded to a warning.
    build_url = AsyncMock(side_effect=KeyError("missing_field"))

    with (
        patch("app.services.integrations.custom_crud.build_oauth_auth_url", build_url),
        patch("app.services.integrations.custom_crud.log") as mock_log,
    ):
        result = await _build_oauth_result(mcp_client, INTEGRATION_ID)

    assert result.status == "failed"
    assert result.error == "OAuth required but discovery failed: 'missing_field'"
    mock_log.warning.assert_not_called()
    mock_log.error.assert_called_once()
    args, kwargs = mock_log.error.call_args
    assert "OAuth discovery failed unexpectedly" in args[0]
    assert "missing_field" in kwargs["error"]
    assert kwargs["integration_id"] == INTEGRATION_ID
    assert kwargs["error_type"] == "KeyError"
