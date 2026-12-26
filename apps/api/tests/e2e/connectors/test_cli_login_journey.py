"""A connector's CLI sign-in end to end: the real CLI starts its device flow against the simulator.

start -> the card shows the link and code the CLI printed -> the simulator approves as the user
would in a browser (and the code it shows is typed back where the CLI needs one) -> the CLI's
login files are captured and sealed -> a read and a write run on the captured login ->
disconnect. Only the provider is a stand-in.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import until
from tests.e2e.connectors.cases import CASES, DRAFTS
from tests.e2e.connectors.provider_sim import (
    FLY_AUTH_CODE,
    KEYS,
    ProviderSim,
)
from tests.e2e.connectors.test_key_journey import _answer, _run, _visible

from app.models.connector_credentials import (
    CliLoginCredential,
)
from app.models.connector_login import CliLoginConnected, CliLoginState, CliLoginWaiting
from app.services.connectors.cli_login import (
    start_login,
)
from app.services.connectors.cli_login_state import (
    login_status,
    submit_code,
)
from app.services.connectors.connect import disconnect_connector
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import CredentialPurpose

pytestmark = [
    pytest.mark.usefixtures(
        "real_redis", "pg_engine", "credential_key", "docker_runner", "delivery_edges"
    ),
    pytest.mark.timeout(1800),
]

_POLL_SECONDS = 0.5
_PHASE_TIMEOUT_SECONDS = 240


@dataclass(frozen=True)
class LoginCase:
    """What the card must show, what the user types back, and where the CLI keeps its login."""

    connector_id: str
    service: str
    url_prefix: str
    user_code: str | None
    capture_prefix: str
    # The code the provider shows after approval, typed into the card for the CLI.
    typed_code: str | None = None
    # What the provider's page shows after approval, from the link the card shows.
    grant: Callable[[str], str] | None = None
    # Why the sign-in cannot run against the simulator, when it cannot.
    not_simulable: str | None = None


LOGINS: dict[str, LoginCase] = {
    case.connector_id: case
    for case in (
        LoginCase(
            "github-cli", "github", "https://github.com/login/device", "SIM1-2345", "~/.config/gh"
        ),
        LoginCase(
            "doppler-cli",
            "doppler",
            "https://dashboard.doppler.com/workplace/auth/cli",
            "sim_doppler_auth_code_words",
            "~/.doppler",
        ),
        LoginCase(
            "flyctl",
            "fly",
            "https://fly.io/app/auth/cli/",
            None,
            "~/.fly",
            typed_code=FLY_AUTH_CODE,
        ),
        LoginCase(
            DRAFTS["kapso"]["integration_id"],
            "kapso",
            "https://app.kapso.ai/oauth/device",
            "SIMK-CODE",
            "~/.kapso",
        ),
    )
}


def _seen(sim: ProviderSim) -> list[tuple[object, ...]]:
    """List what the providers received, one short row each, for a failure message."""
    return [(r["method"], r["host"], r["path"], r["status"]) for r in sim.requests()]


async def _until(
    user_id: str, connector_id: str, phase: type[CliLoginState], sim: ProviderSim
) -> CliLoginState:
    async def reached() -> CliLoginState | None:
        state = await login_status(user_id, connector_id)
        if isinstance(state, phase):
            return state
        assert state is None or state.phase in ("starting", "waiting", "completing"), (
            state,
            _seen(sim),
        )
        return None

    state = await until(
        reached,
        f"{connector_id} sign-in reached {phase.__name__}",
        within=_PHASE_TIMEOUT_SECONDS,
        every=_POLL_SECONDS,
        seen=lambda: _seen(sim),
    )
    assert state is not None
    return state


@pytest.mark.parametrize("connector_id", list(LOGINS), ids=lambda cid: CASES[cid].label)
async def test_cli_sign_in(
    pg_engine: AsyncEngine, user_id: str, journey_sim: ProviderSim, connector_id: str
) -> None:
    login = LOGINS[connector_id]
    if login.not_simulable:
        pytest.skip(login.not_simulable)
    case = CASES[connector_id]
    await start_login(user_id, connector_id)

    waiting = await _until(user_id, connector_id, CliLoginWaiting, journey_sim)
    assert isinstance(waiting, CliLoginWaiting)
    assert waiting.verification_url.startswith(login.url_prefix), waiting.verification_url
    assert waiting.user_code == login.user_code
    assert waiting.needs_code == (login.typed_code is not None)

    journey_sim.approve(
        login.service, login.grant(waiting.verification_url) if login.grant else "1"
    )
    if login.typed_code is not None:
        await submit_code(user_id, connector_id, waiting.session_id, login.typed_code)
    await _until(user_id, connector_id, CliLoginConnected, journey_sim)

    stored = await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN)
    assert isinstance(stored, CliLoginCredential)
    assert any(path.startswith(login.capture_prefix) for path in stored.files), list(stored.files)
    async with pg_engine.connect() as conn:
        raw = (
            await conn.execute(
                text("SELECT credential FROM mcp_credentials WHERE user_id = :u"), {"u": user_id}
            )
        ).scalar_one()
    assert raw.startswith("v2.") and KEYS[login.service] not in raw

    read = await _run(user_id, connector_id, case.read)
    assert _answer(read)["ok"] is True, (read.content, journey_sim.unmatched())
    assert case.read_expect in _visible(read)
    visible = _visible(read)
    if not case.reads_only:
        write = await _run(user_id, connector_id, case.write)
        assert _answer(write)["ok"] is True, (write.content, journey_sim.unmatched())
        assert any(
            r["method"] == case.write_request[0]
            and r["path"] == case.write_request[1]
            and r["authed"]
            for r in journey_sim.requests(login.service)
        )
        visible += _visible(write)
    assert KEYS[login.service] not in visible
    assert journey_sim.unmatched() == [], journey_sim.unmatched()

    await disconnect_connector(user_id, connector_id, remove=True)
    assert await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN) is None
