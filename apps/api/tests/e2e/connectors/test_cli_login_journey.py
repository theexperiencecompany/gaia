"""A connector's CLI sign-in end to end: the real CLI starts its device flow against the simulator.

start -> the card shows the link and code the CLI printed -> the simulator approves as the user
would in a browser -> the CLI's login files are captured and sealed -> a read and a write run
on the captured login -> disconnect. Only the provider is a stand-in.
"""

import asyncio
import json
import time

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.e2e.connectors.cases import CASES
from tests.e2e.connectors.provider_sim import KEYS, ProviderSim
from tests.e2e.connectors.test_key_journey import _run, _visible

from app.models.connector_auth import CliLoginCredential
from app.models.connector_login import CliLoginConnected, CliLoginState, CliLoginWaiting
from app.services.connectors.cli_login import login_status, start_login
from app.services.connectors.connect import disconnect_connector
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import CredentialPurpose

pytestmark = [
    pytest.mark.usefixtures(
        "mongo_db", "real_redis", "pg_engine", "credential_key", "docker_runner", "delivery_edges"
    ),
    pytest.mark.timeout(1800),
]

CONNECTOR_ID = "github-cli"
_POLL_SECONDS = 0.5
_PHASE_TIMEOUT_SECONDS = 240


async def _until(user_id: str, connector_id: str, phase: type[CliLoginState]) -> CliLoginState:
    deadline = time.monotonic() + _PHASE_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        state = await login_status(user_id, connector_id)
        if isinstance(state, phase):
            return state
        assert state is None or state.phase in ("starting", "waiting", "completing"), state
        await asyncio.sleep(_POLL_SECONDS)
    raise TimeoutError(f"{connector_id} sign-in never reached {phase.__name__}")


async def test_github_device_sign_in(
    pg_engine: AsyncEngine, user_id: str, journey_sim: ProviderSim
) -> None:
    case = CASES["github-cli"]
    await start_login(user_id, "github-cli")

    waiting = await _until(user_id, "github-cli", CliLoginWaiting)
    assert isinstance(waiting, CliLoginWaiting)
    assert waiting.verification_url == "https://github.com/login/device"
    assert waiting.user_code == "SIM1-2345"
    assert not waiting.needs_code

    journey_sim.approve("github")
    await _until(user_id, "github-cli", CliLoginConnected)

    stored = await ConnectorCredentialStore(user_id).get("github-cli", CredentialPurpose.RUN)
    assert isinstance(stored, CliLoginCredential)
    assert any(path.startswith("~/.config/gh") for path in stored.files), list(stored.files)
    async with pg_engine.connect() as conn:
        raw = (
            await conn.execute(
                text("SELECT credential FROM mcp_credentials WHERE user_id = :u"), {"u": user_id}
            )
        ).scalar_one()
    assert raw.startswith("v2.") and KEYS["github"] not in raw

    read = await _run(user_id, "github-cli", case.read)
    assert json.loads(read.content)["ok"] is True, read.content
    assert case.read_expect in _visible(read)
    write = await _run(user_id, "github-cli", case.write)
    assert json.loads(write.content)["ok"] is True, write.content
    assert any(
        r["method"] == "POST" and r["path"] == "/repos/sim-octocat/hello/issues" and r["authed"]
        for r in journey_sim.requests("github")
    )
    assert KEYS["github"] not in f"{_visible(read)}{_visible(write)}"
    assert journey_sim.unmatched() == [], journey_sim.unmatched()

    await disconnect_connector(user_id, "github-cli")
    assert await ConnectorCredentialStore(user_id).get("github-cli", CredentialPurpose.RUN) is None
