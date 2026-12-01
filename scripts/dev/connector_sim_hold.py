"""Hold the provider simulator up for a live stack, until told to stop.

Builds the named connectors' runner images first (an install must still reach the real download
hosts), then takes the provider names on the sandbox network. Writes ca_path and dir into the
control directory, and exits when a file named stop appears there.

Run: python connector_sim_hold.py CONTROL_DIR CONNECTOR_ID...
"""

import asyncio
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from tests.e2e.connectors.provider_sim import running_sim

from app.config.oauth_config import get_integration_by_id
from app.services.connectors.docker_runner import DockerConnectorRunner
from app.services.connectors.install import install_hosts
from app.services.connectors.runner import RunOutcome, RunRequest

_BUILD_TIMEOUT_SECONDS = 600


async def build_image(connector_id: str) -> None:
    integration = get_integration_by_id(connector_id)
    if integration is None or integration.connector_config is None:
        raise SystemExit(f"{connector_id} is not a catalog connector")
    spec = integration.connector_config
    request = RunRequest(
        install=tuple(spec.install),
        install_hosts=install_hosts(spec.install),
        call_hosts=(),
        argv=("true",),
        timeout_seconds=_BUILD_TIMEOUT_SECONDS,
    )
    result = await DockerConnectorRunner().run(request)
    if result.outcome is not RunOutcome.OK:
        raise SystemExit(f"image build for {connector_id} failed: {result.stderr}")


async def build_images(connector_ids: list[str]) -> None:
    for connector_id in connector_ids:
        await build_image(connector_id)


def hold(control: Path) -> None:
    with running_sim() as sim, sim.impersonating():
        (control / "ca_path").write_text(sim.ca_path)
        (control / "dir").write_text(str(sim.directory))
        while not (control / "stop").exists():
            time.sleep(1)


if __name__ == "__main__":
    asyncio.run(build_images(sys.argv[2:]))
    hold(Path(sys.argv[1]))
