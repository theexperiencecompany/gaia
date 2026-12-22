"""The provider simulator (tools/provider-sim) as a container a connector call reaches over TLS.

The container joins the connector sandbox network under every provider host's name, so the
egress proxy a call runs behind resolves the real hostnames to it. It serves one certificate
for all of them, signed by a CA the harness hands to the call containers (CONNECTOR_SIM_CA_PATH).
A REST call leaves from the API itself, so it dials the published port (CONNECTOR_SIM_ADDRESS).
"""

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.x509.oid import NameOID

from app.constants.sandbox import LOCAL_SANDBOX_NETWORK
from app.models.connector_models import ConnectorSpec
from app.services.connectors.docker_runner import DockerConnectorRunner
from app.services.connectors.install import install_hosts, install_is_open
from app.services.connectors.runner import RunOutcome, RunRequest

REPO_ROOT = Path(__file__).resolve().parents[5]
SIM_DIR = REPO_ROOT / "tools" / "provider-sim"
SIM_IMAGE = "python:3.12-alpine"
# Who started a simulator, so a later run can tell a dead run's leftover from a live one.
_OWNER_LABEL = "gaia.provider-sim.owner"
_SIM_PREFIX = "gaia-provider-sim-"
_OWNER_FORMAT = '{{.Names}} {{.Label "gaia.provider-sim.owner"}}'
_READY_TIMEOUT_SECONDS = 30
_BUILD_TIMEOUT_SECONDS = 600
_CERT_DAYS = 2

sys.path.insert(0, str(SIM_DIR))
from fixtures import (
    FLY_AUTH_CODE,
    GITLAB_OWN_HOST,
    KEYS,
    PLANETSCALE_TOKEN_ID,
    SERVICES,
    SUPABASE_VERIFICATION_CODE,
    TWILIO_SID,
)
from rest_apis import REST_APIS, RestApi

__all__ = [
    "FLY_AUTH_CODE",
    "GITLAB_OWN_HOST",
    "KEYS",
    "PLANETSCALE_TOKEN_ID",
    "REST_APIS",
    "SERVICES",
    "SUPABASE_VERIFICATION_CODE",
    "TWILIO_SID",
    "ProviderSim",
    "RestApi",
    "build_runner_image",
    "running_sim",
    "supabase_login_grant",
]


def _name(common: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])


def _write_pki(directory: Path, hosts: list[str]) -> None:
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (
        x509.CertificateBuilder()
        .subject_name(_name("GAIA provider-sim CA"))
        .issuer_name(_name("GAIA provider-sim CA"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=_CERT_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(_name("provider-sim"))
        .issuer_name(ca.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=_CERT_DAYS))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName(h) for h in hosts]
                + [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    (directory / "ca.pem").write_bytes(ca.public_bytes(pem))
    (directory / "cert.pem").write_bytes(leaf.public_bytes(pem))
    (directory / "key.pem").write_bytes(
        leaf_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )


_LOOPBACK = "127.0.0.1"


class ProviderSim:
    """One running simulator: its control directory is the test's window onto what providers saw."""

    def __init__(self, directory: Path, container: str, hosts: list[str], port: int = 443) -> None:
        self.directory = directory
        self.container = container
        self._hosts = hosts
        self.port = port

    @contextmanager
    def impersonating(self) -> Iterator[None]:
        """Answer to every provider host's name on the sandbox network, only while a call runs.

        An install must still reach the real download hosts (github.com), so the names are
        taken after the call image is built and given back right after.
        """
        self._rejoin([arg for host in self._hosts for arg in ("--alias", host)])
        try:
            yield
        finally:
            self._rejoin([])

    def _rejoin(self, aliases: list[str]) -> None:
        _docker("network", "disconnect", LOCAL_SANDBOX_NETWORK, self.container)
        _docker("network", "connect", *aliases, LOCAL_SANDBOX_NETWORK, self.container)

    @property
    def address(self) -> str:
        """Where this host reaches the simulator: what a REST call, sent from the API, dials."""
        return f"{_LOOPBACK}:{self.port}"

    @property
    def ca_path(self) -> str:
        return str(self.directory / "ca.pem")

    def requests(self, service: str | None = None) -> list[dict[str, object]]:
        """Every request the providers received, oldest first, optionally one provider's."""
        log = self.directory / "requests.jsonl"
        if not log.exists():
            return []
        rows = [json.loads(line) for line in log.read_text().splitlines() if line]
        return [r for r in rows if service is None or r["service"] == service]

    def unmatched(self) -> list[dict[str, object]]:
        """Return the requests no fixture answered; the simulator replied 404 naming the route."""
        return [r for r in self.requests() if not r["matched"]]

    def approve(self, service: str, grant: str = "1") -> None:
        """Approve a provider's pending device sign-in, as the user would in their browser.

        grant is what the provider's page then shows the user, for a sign-in that needs it typed back.
        """
        (self.directory / f"approved-{service}").write_text(grant)

    def forget(self) -> None:
        """Clear the request log and any approval between journeys."""
        (self.directory / "requests.jsonl").unlink(missing_ok=True)
        for approval in self.directory.glob("approved-*"):
            approval.unlink()


def supabase_login_grant(login_url: str, access_token: str) -> str:
    """Seal the token to the key in the CLI's login link, as the supabase dashboard does on approval."""
    query = parse_qs(urlsplit(login_url).query)
    cli_key = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), bytes.fromhex(query["public_key"][0])
    )
    server_key = ec.generate_private_key(ec.SECP256R1())
    nonce = os.urandom(12)
    sealed = AESGCM(server_key.exchange(ec.ECDH(), cli_key)).encrypt(
        nonce, access_token.encode(), None
    )
    server_public = server_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return json.dumps(
        {
            "id": query["session_id"][0],
            "created_at": datetime.now(UTC).isoformat(),
            "access_token": sealed.hex(),
            "public_key": server_public.hex(),
            "nonce": nonce.hex(),
        }
    )


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True)  # nosec B603 B607


async def build_runner_image(spec: ConnectorSpec) -> None:
    """Build a connector's runner image, before the simulator takes the names it downloads from."""
    request = RunRequest(
        install=tuple(spec.install),
        install_hosts=install_hosts(spec.install),
        call_hosts=(),
        argv=("true",),
        timeout_seconds=_BUILD_TIMEOUT_SECONDS,
        install_open=install_is_open(spec.install),
    )
    result = await DockerConnectorRunner().run(request)
    if result.outcome is not RunOutcome.OK:
        raise RuntimeError(f"image build for {spec.provider_domain} failed: {result.stderr}")


@contextmanager
def running_sim(
    stub_hosts: Iterable[str] = (), stub_answers: Mapping[str, object] | None = None
) -> Iterator[ProviderSim]:
    """Start the simulator on the connector sandbox network; remove it on exit.

    With stub_answers it is a stub: it also answers on stub_hosts, takes any credential and
    never 404s, so a tool with no fixtures still shows every request it makes.
    """
    hosts = sorted({host for service in SERVICES for host in service.hosts} | set(stub_hosts))
    with tempfile.TemporaryDirectory(prefix="provider-sim-") as tmp:
        directory = Path(tmp)
        _write_pki(directory, hosts)
        if stub_answers is not None:
            (directory / "answers.json").write_text(json.dumps(stub_answers))
        for child in directory.iterdir():
            child.chmod(0o644)
        directory.chmod(0o777)
        container = f"{_SIM_PREFIX}{uuid.uuid4().hex[:8]}"
        port = _free_port()
        _docker("network", "create", LOCAL_SANDBOX_NETWORK) if not _network_exists() else None
        _claim_provider_hosts()
        _docker(
            "run",
            "--detach",
            "--name",
            container,
            "--label",
            f"{_OWNER_LABEL}={os.getpid()}",
            "--network",
            LOCAL_SANDBOX_NETWORK,
            "--publish",
            # A port of our own choosing: docker redraws a random one each time the network is rejoined.
            f"{_LOOPBACK}:{port}:443",
            "--memory",
            "128m",
            "--env",
            "SIM_CONTROL_DIR=/sim",
            "--volume",
            f"{SIM_DIR}:/sim-app:ro",
            "--volume",
            f"{directory}:/sim",
            "--workdir",
            "/sim-app",
            SIM_IMAGE,
            "python3",
            "/sim-app/server.py",
            "/sim",
        )
        try:
            deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
            while not (directory / "ready").exists():
                if time.monotonic() > deadline:
                    logs = subprocess.run(  # nosec B603
                        ["docker", "logs", container],
                        capture_output=True,
                        text=True,
                        check=False,  # nosec B607
                    )
                    raise TimeoutError(
                        f"provider-sim never became ready: {logs.stdout}{logs.stderr}"
                    )
                time.sleep(0.2)
            yield ProviderSim(directory, container, hosts, port)
        finally:
            subprocess.run(["docker", "rm", "--force", container], capture_output=True, check=False)  # nosec B603 B607


def _free_port() -> int:
    with socket.create_server((_LOOPBACK, 0)) as probe:
        port: int = probe.getsockname()[1]
    return port


def _claim_provider_hosts() -> None:
    """Remove simulators whose run died; refuse to start beside one that is still running.

    Every simulator answers the provider hosts as network aliases, so a second one would split
    their DNS between two certificate authorities.
    """
    listed = _docker("ps", "--all", "--filter", f"name={_SIM_PREFIX}", "--format", _OWNER_FORMAT)
    for line in listed.stdout.splitlines():
        # A simulator from before the owner label carries none, so it is a dead run's.
        container, _, owner = line.partition(" ")
        if owner.strip().isdigit() and _process_alive(int(owner)):
            raise RuntimeError(
                f"provider-sim {container} of live process {owner} already answers the provider "
                "hosts; wait for that run to finish"
            )
        _docker("rm", "--force", container)


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _network_exists() -> bool:
    return (
        subprocess.run(
            ["docker", "network", "inspect", LOCAL_SANDBOX_NETWORK],  # nosec B607
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
