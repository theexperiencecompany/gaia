"""The exact 422 a malformed server-scoped tool key produces, through the real error handler."""

from http import HTTPStatus
import json
from unittest.mock import patch

from fastapi import Request
import pytest

from app.core.exception_handlers import app_error_handler
from app.services.hil.preferences import (
    MalformedToolKeyError,
    NoRuleUnderKeyError,
    set_tool_override,
    update_hil_preferences,
)

from .conftest import USER_ID

HANDLERS_LOG = "app.core.exception_handlers.wide_log"
MALFORMED_KEY = "mcp:posthog"


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "PUT",
            "path": "/api/v1/approvals/preferences",
            "headers": [],
            "query_string": b"",
        }
    )


@pytest.mark.unit
class TestMalformedToolKeyEnvelope:
    async def test_the_refusal_renders_the_exact_client_envelope(self) -> None:
        with patch(HANDLERS_LOG):
            response = await app_error_handler(_request(), MalformedToolKeyError(MALFORMED_KEY))

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        body = json.loads(bytes(response.body))
        assert body["message"] == "Malformed tool key"
        assert (
            body["why"]
            == "A scoped key reads mcp:<integration_id>:<tool name> or connector:<integration_id>:<command type>."
        )
        assert MALFORMED_KEY not in json.dumps(body)

    async def test_the_offending_key_is_recorded_on_the_wide_event_under_key(self) -> None:
        with patch(HANDLERS_LOG) as wide_log:
            await app_error_handler(_request(), MalformedToolKeyError(MALFORMED_KEY))

        wide_log.warning.assert_called_once_with(
            "app_error",
            error={
                "message": "Malformed tool key",
                "why": "A scoped key reads mcp:<integration_id>:<tool name> or connector:<integration_id>:<command type>.",
                "key": MALFORMED_KEY,
            },
            status_code=422,
            path="/api/v1/approvals/preferences",
            method="PUT",
        )

    async def test_a_refused_override_raises_the_error_carrying_the_original_cause(self) -> None:
        with pytest.raises(MalformedToolKeyError) as refused:
            await set_tool_override(USER_ID, MALFORMED_KEY, True)

        assert refused.value.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert refused.value.message == "Malformed tool key"
        assert refused.value.meta == {"key": MALFORMED_KEY}
        assert isinstance(refused.value.__cause__, ValueError)
        assert str(refused.value.__cause__) == f"Malformed HIL tool key: {MALFORMED_KEY}"


@pytest.mark.parametrize("key", ["browser_submit", "browser_submit:pay", "browser_submit:delete"])
async def test_a_rule_the_gate_would_never_read_is_refused_before_it_is_stored(key: str) -> None:
    """S3: a bare browser_submit switch did nothing, and a payment or a delete always asks."""
    with pytest.raises(NoRuleUnderKeyError) as refused:
        await set_tool_override(USER_ID, key, False)
    assert refused.value.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert refused.value.message == "No approval rule can be set under this key"
    assert refused.value.why == (
        "browser_submit keeps its rules per kind (agree, send, submit); any other asks every time"
    )
    assert refused.value.meta == {"key": key}
    with pytest.raises(NoRuleUnderKeyError):
        await update_hil_preferences(USER_ID, tool_overrides={key: False})
