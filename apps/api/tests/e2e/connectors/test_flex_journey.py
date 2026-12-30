"""What a drafted connector may do beyond a catalog one, in the real docker runner against the simulator.

A script install runs before any key exists and is built once; a user's own host joins their
calls alone and is refused the moment it stops resolving to a public address; a call that asks
for more than the default time asks first and then outlives the default; a free user runs one
call at a time and every run is charged its runner seconds.
"""

import asyncio
import json
import subprocess
import time

from langchain_core.messages import ToolMessage
import pytest
from tests.e2e.connectors.cases import CASES, DRAFTS
from tests.e2e.connectors.provider_sim import GITLAB_OWN_HOST, KEYS, ProviderSim
from tests.unit.services.hil.conftest import make_request

from app.agents.tools.connector_tools import run_connector
from app.api.v1.middleware.tiered_rate_limiter import tiered_limiter
from app.config.deployment import DeploymentKind
from app.config.rate_limits import RateLimitPeriod
from app.config.settings import settings
from app.constants.connectors import (
    CONNECTOR_CALL_TIMEOUT_SECONDS,
    CONNECTOR_RUNNER_SECONDS_FEATURE,
    RUN_CONNECTOR_TOOL,
)
from app.db.redis import redis_cache
from app.services.connectors.connect import connect_connector
from app.services.connectors.docker_runner import connector_image
from app.services.connectors.service import load_connector
from app.services.hil.connector_risk import read_connector_call
from app.services.hil.policy import (
    CallPolicy,
    PolicyAllow,
    asks_every_time,
    resolve_policy,
)
from app.services.hil.utils import WhyAsked
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import CredentialPurpose
from shared.py.approvals import HilAskReason, HilGuardSource

pytestmark = [
    pytest.mark.usefixtures(
        "real_redis", "pg_engine", "credential_key", "docker_runner", "delivery_edges"
    ),
    pytest.mark.timeout(1800),
]

SCRIPTED = DRAFTS["plausible-script"]["integration_id"]
HOSTED = DRAFTS["gitlab-hosted"]["integration_id"]


async def _run(user_id: str, connector_id: str, argv: list[str], **extra: object) -> ToolMessage:
    result = await run_connector.ainvoke(
        {
            "name": RUN_CONNECTOR_TOOL,
            "args": {"connector_id": connector_id, "argv": argv, **extra},
            "id": "call-1",
            "type": "tool_call",
        },
        config={"configurable": {"user_id": user_id}},
    )
    assert isinstance(result, ToolMessage)
    return result


def _stdout(message: ToolMessage) -> str:
    assert isinstance(message.content, str)
    answer = json.loads(message.content)
    assert answer["ok"] is True, message.content
    return str(answer["stdout"])


def _image_id(image: str) -> str:
    return subprocess.run(  # nosec B603 B607
        ["docker", "image", "inspect", "--format", "{{.Id}}", image],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.mark.parametrize("connector_id", [SCRIPTED], ids=["plausible-script"])
async def test_a_script_install_never_saw_the_key_and_is_built_once(
    connector_id: str, user_id: str, journey_sim: ProviderSim
) -> None:
    case = CASES[connector_id]
    _, spec = await load_connector(user_id, connector_id)
    image = connector_image(tuple(spec.install))
    built = _image_id(image)

    connected = await connect_connector(user_id, connector_id, case.fields)
    assert connected.status == "connected", (connected.error, journey_sim.unmatched())
    seen_by_install = _stdout(await _run(user_id, connector_id, ["install-env"]))
    started = time.monotonic()
    sites = _stdout(await _run(user_id, connector_id, case.read))
    warm_seconds = time.monotonic() - started

    # What the script could read while it ran: its env and the home, before any key was there.
    assert "PATH=" in seen_by_install
    assert KEYS["plausible"] not in seen_by_install
    assert "PLAUSIBLE_API_KEY" not in seen_by_install
    assert case.read_expect in sites
    # Three calls, one image: the install was never repeated.
    assert _image_id(image) == built
    assert warm_seconds < 30, warm_seconds


@pytest.mark.parametrize("connector_id", [HOSTED], ids=["gitlab-hosted"])
async def test_a_users_own_host_is_reached_by_their_calls_alone_and_only_at_an_allowed_address(
    connector_id: str,
    user_id: str,
    journey_sim: ProviderSim,
    sim_dns: dict[str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = CASES[connector_id]
    sim = journey_sim

    sim_dns[GITLAB_OWN_HOST] = ["10.0.0.5"]
    with monkeypatch.context() as cloud:
        cloud.setattr(settings, "ENV", DeploymentKind.PRODUCTION.value)
        refused = await connect_connector(user_id, connector_id, case.fields)
    assert refused.status == "error"
    assert (refused.error or "").startswith(
        f"GAIA can't reach {GITLAB_OWN_HOST}: it must be a public https host"
    )
    sim_dns[GITLAB_OWN_HOST] = ["169.254.169.254"]
    with monkeypatch.context() as selfhost:
        selfhost.setattr(settings, "ENV", DeploymentKind.SELFHOST.value)
        metadata = await connect_connector(user_id, connector_id, case.fields)
    assert metadata.status == "error"
    assert "metadata" in (metadata.error or ""), metadata.error
    assert await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN) is None
    assert sim.requests("gitlab") == []

    literal = await connect_connector(
        user_id, connector_id, {**case.fields, "host": "169.254.169.254"}
    )
    assert literal.status == "error" and "isn't a host GAIA can use" in (literal.error or "")

    del sim_dns[GITLAB_OWN_HOST]
    connected = await connect_connector(user_id, connector_id, case.fields)
    assert connected.status == "connected", (connected.error, sim.unmatched())
    assert connected.message == f"Connected as {case.identity}"
    assert case.read_expect in _stdout(await _run(user_id, connector_id, case.read))
    reached = [(r["host"], r["authed"]) for r in sim.requests("gitlab")]
    assert reached == [(GITLAB_OWN_HOST, True), (GITLAB_OWN_HOST, True)]

    # DNS rebinding: the name now points inside. GAIA Cloud refuses before a runner exists, and so
    # does a self-host once one address is metadata.
    sim_dns[GITLAB_OWN_HOST] = ["203.0.114.7", "192.168.1.10"]
    with monkeypatch.context() as cloud:
        cloud.setattr(settings, "ENV", DeploymentKind.PRODUCTION.value)
        rebound = await _run(user_id, connector_id, case.read)
    sim_dns[GITLAB_OWN_HOST] = ["192.168.1.10", "169.254.169.254"]
    with monkeypatch.context() as selfhost:
        selfhost.setattr(settings, "ENV", DeploymentKind.SELFHOST.value)
        to_metadata = await _run(user_id, connector_id, case.read)
    for refused_call in (rebound, to_metadata):
        assert str(refused_call.content).startswith(
            f"Error: not run. GAIA can't reach {GITLAB_OWN_HOST}"
        )
    assert len(sim.requests("gitlab")) == 2

    # Reconnected on gitlab.com itself, their calls no longer reach the host they left.
    del sim_dns[GITLAB_OWN_HOST]
    await connect_connector(user_id, connector_id, {**case.fields, "host": "gitlab.com"})
    await _run(user_id, connector_id, case.read)
    assert [r["host"] for r in sim.requests("gitlab")[2:]] == ["gitlab.com", "gitlab.com"]


@pytest.mark.parametrize("connector_id", [SCRIPTED], ids=["plausible-script"])
async def test_a_call_asking_for_more_time_asks_first_then_outlives_the_default(
    connector_id: str, user_id: str, journey_sim: ProviderSim
) -> None:
    case = CASES[connector_id]
    seconds = CONNECTOR_CALL_TIMEOUT_SECONDS + 5
    connected = await connect_connector(user_id, connector_id, case.fields)
    assert connected.status == "connected", connected.error

    async def policy(args: dict[str, object]) -> tuple[CallPolicy, bool]:
        connector = await read_connector_call(user_id, RUN_CONNECTOR_TOOL, args)
        assert connector is not None
        request = make_request(name=RUN_CONNECTOR_TOOL, args=args)
        decided = await resolve_policy(request, user_id, RUN_CONNECTOR_TOOL, connector)
        return decided, asks_every_time(RUN_CONNECTOR_TOOL, args, connector)

    short: dict[str, object] = {"connector_id": connector_id, "argv": ["wait", "1"]}
    long: dict[str, object] = {**short, "argv": ["wait", str(seconds)], "timeout_seconds": 150}
    assert await policy(short) == (PolicyAllow(), False)
    assert await policy(long) == (WhyAsked(HilAskReason.CONNECTOR, HilGuardSource.CONNECTOR), True)

    started = time.monotonic()
    waited = _stdout(await _run(user_id, connector_id, ["wait", str(seconds)], timeout_seconds=150))
    elapsed = time.monotonic() - started

    assert f"waited {seconds}" in waited
    assert elapsed > CONNECTOR_CALL_TIMEOUT_SECONDS


@pytest.mark.parametrize("connector_id", [SCRIPTED], ids=["plausible-script"])
async def test_a_free_user_runs_one_call_at_a_time_and_is_charged_the_seconds_each_took(
    connector_id: str, user_id: str, journey_sim: ProviderSim
) -> None:
    case = CASES[connector_id]
    connected = await connect_connector(user_id, connector_id, case.fields)
    assert connected.status == "connected", connected.error
    day = tiered_limiter._get_redis_key(
        user_id, CONNECTOR_RUNNER_SECONDS_FEATURE, RateLimitPeriod.DAY
    )
    after_connect = int(await redis_cache.get(day, int) or 0)

    first, second = await asyncio.gather(
        _run(user_id, connector_id, ["wait", "6"]),
        _run(user_id, connector_id, ["wait", "6"]),
    )

    answers = sorted(str(message.content) for message in (first, second))
    assert answers[0].startswith(
        "Error: not run. 1 connector call already running, the most this plan runs at once."
    )
    assert "waited 6" in answers[1]
    # The verify call of the connect was charged, then the one call that ran: at least its 6 s.
    assert after_connect >= 1
    assert int(await redis_cache.get(day, int) or 0) >= after_connect + 6
    # The slot is free again once the run ended.
    assert "waited 1" in _stdout(await _run(user_id, connector_id, ["wait", "1"]))
