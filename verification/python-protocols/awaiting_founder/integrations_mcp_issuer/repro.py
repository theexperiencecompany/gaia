"""An MCP OAuth callback stores a JWT access token whose issuer is not the authorization server's.

Run from the repo root (no services needed):
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/integrations_mcp_issuer/repro.py
Real: handle_oauth_callback (apps/api/app/services/mcp/mcp_oauth.py:473) and validate_jwt_issuer.
Stubbed at their seams (inputs and storage, not the check): the state lookup, integration and discovery
reads, the SSRF host check, the token endpoint's answer (a JWT issued by someone else) and the stores.
"""

import asyncio
import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.models.mcp_config import McpGrant
from app.services.mcp import mcp_oauth
from app.utils.mcp_oauth_utils import validate_jwt_issuer

EXPECTED_ISSUER = "https://auth.example.com"
FOREIGN_ISSUER = "https://attacker.example.net"


def jwt_issued_by(issuer: str) -> str:
    def part(data: dict[str, str]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'RS256'})}.{part({'iss': issuer, 'sub': 'u'})}.signature"


async def main() -> int:
    token = jwt_issued_by(FOREIGN_ISSUER)
    print(
        f"validate_jwt_issuer(token issued by {FOREIGN_ISSUER}, expected {EXPECTED_ISSUER}) = "
        f"{validate_jwt_issuer(token, EXPECTED_ISSUER, 'srv')}"
    )
    store = SimpleNamespace(
        user_id="6812f0b3c9a14e2b7d5a91cc",
        verify_oauth_state=AsyncMock(return_value=(True, "verifier")),
        get_and_delete_oauth_nonce=AsyncMock(return_value=None),
        store_oauth_tokens=AsyncMock(),
    )
    oauth_config = SimpleNamespace(
        as_metadata=SimpleNamespace(
            token_endpoint=f"{EXPECTED_ISSUER}/token", issuer=EXPECTED_ISSUER
        ),
        resource="https://mcp.example.com",
    )
    exchanged = SimpleNamespace(
        access_token=token, refresh_token="r", expires_in=3600, scope=None, id_token=None
    )
    connect = AsyncMock()
    with (
        patch.object(
            mcp_oauth.IntegrationResolver,
            "resolve",
            AsyncMock(return_value=SimpleNamespace(mcp_config=object(), name="srv")),
        ),
        patch.object(mcp_oauth, "discover_oauth_config", AsyncMock(return_value=oauth_config)),
        patch.object(mcp_oauth, "assert_may_carry_credentials", AsyncMock()),
        patch.object(
            mcp_oauth,
            "resolve_oauth_client",
            AsyncMock(return_value=SimpleNamespace(client_id="c", client_secret=None)),
        ),
        patch.object(mcp_oauth, "_exchange_code_for_tokens", AsyncMock(return_value=exchanged)),
        patch.object(mcp_oauth, "update_user_integration_status", AsyncMock()),
    ):
        await mcp_oauth.handle_oauth_callback(
            store, "srv", McpGrant(state="state", code="code"), "https://app/cb", connect
        )
    stored = store.store_oauth_tokens.await_count == 1
    print(
        f"handle_oauth_callback returned normally; token stored: {stored}; connect_after_oauth awaited: {connect.await_count == 1}"
    )
    print("REPRODUCED: a token from a foreign issuer was stored" if stored else "not reproduced")
    return 0 if stored else 1


sys.exit(asyncio.run(main()))
