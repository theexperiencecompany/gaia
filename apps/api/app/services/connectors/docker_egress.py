"""Self-host connector egress: a container's only way out is a proxy that reaches its hosts.

Each call, and each image's install, gets its own internal docker network, which has
no route out and no DNS for outside names, and one squid container on that network
and the sandbox bridge. Squid allows CONNECT to port 443 of the hosts and nothing
else (an install may also fetch plain http, which apt uses), and never sees inside
the TLS. A tool that ignores the proxy env reaches nothing. A script install reaches
any host, and a user's own host is reached too, but both only at public addresses:
squid checks the address it is about to dial, so a name that later resolves to a
private one (DNS rebinding) is refused.

Everything is labelled with when it expires, so what a crashed process left behind
is swept the next time a process runs a connector (sweep_expired).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
import re
import time

from app.constants.connectors import (
    CONNECTOR_DOCKER_EXPIRES_LABEL,
    CONNECTOR_DOCKER_EXPIRY_SLACK_SECONDS,
    CONNECTOR_DOCKER_LABEL,
    CONNECTOR_EGRESS_PROXY_BINARY,
    CONNECTOR_EGRESS_PROXY_IMAGE,
    CONNECTOR_EGRESS_PROXY_MEMORY_LIMIT,
    CONNECTOR_EGRESS_PROXY_PIDS_LIMIT,
    CONNECTOR_EGRESS_PROXY_PORT,
    CONNECTOR_NON_PUBLIC_RANGES,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import LOCAL_SANDBOX_NETWORK
from app.services.sandbox.local_sandbox import LocalSandboxError, run_docker
from shared.py.wide_events import log

_CONFIG_ENV = "SQUID_CONF"
_WILDCARD = "*."
_HTTPS_PORT = 443
_HTTP_PORT = 80
_PROXY_ENV_NAMES = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
_NO_PROXY_ENV_NAMES = ("NO_PROXY", "no_proxy")
# Node's fetch reads the proxy env only when told to; needs Node 24+, which install.py ships.
_NODE_PROXY_ENV = "NODE_USE_ENV_PROXY"


@dataclass(frozen=True)
class EgressProxy:
    """Where a call's container joins, and the env that points its clients at the proxy."""

    network: str
    env: dict[str, str]


def host_pattern(host: str) -> str:
    """Return the anchored regex for one allowed host; "*.x.com" matches subdomains only."""
    if host.startswith(_WILDCARD):
        return rf"^.+\.{re.escape(host.removeprefix(_WILDCARD))}$"
    return rf"^{re.escape(host)}$"


@dataclass(frozen=True)
class EgressRules:
    """What one proxy lets through: CONNECT to port 443 of the hosts, and what widens or guards that."""

    hosts: tuple[str, ...]
    # Also a GET or HEAD to the hosts on port 80, for apt's registries.
    plain_http: bool = False
    # A script install: any host, at a public address.
    any_public_host: bool = False
    # The hosts among hosts a user supplied: let through only at a public address.
    public_only: tuple[str, ...] = ()


def _host_acl(name: str, hosts: tuple[str, ...]) -> str:
    # -n stops squid from matching an IP literal by its reverse DNS name.
    return f"acl {name} dstdom_regex -n -i {' '.join(host_pattern(host) for host in hosts)}"


def _access_lines(rules: EgressRules) -> list[str]:
    """Return the http_access rules, most specific refusal first."""
    lines: list[str] = []
    target = "" if rules.any_public_host else " allowed_hosts"
    if rules.any_public_host or rules.public_only:
        lines.append(f"acl non_public dst {' '.join(CONNECTOR_NON_PUBLIC_RANGES)}")
    if rules.any_public_host:
        lines.append("http_access deny non_public")
    elif rules.public_only:
        lines += [
            _host_acl("user_hosts", rules.public_only),
            "http_access deny user_hosts non_public",
        ]
    if rules.hosts and not rules.any_public_host:
        lines.append(_host_acl("allowed_hosts", rules.hosts))
    if rules.hosts or rules.any_public_host:
        lines.append(f"http_access allow connect_method https_port{target}")
        if rules.plain_http:
            lines += [
                "acl fetch_method method GET HEAD",
                f"acl http_port port {_HTTP_PORT}",
                f"http_access allow fetch_method http_port{target}",
            ]
    return lines


def squid_config(rules: EgressRules) -> str:
    """Return a squid config that tunnels what the rules let through and refuses everything else."""
    lines = [
        f"http_port {CONNECTOR_EGRESS_PROXY_PORT}",
        "acl connect_method method CONNECT",
        f"acl https_port port {_HTTPS_PORT}",
        *_access_lines(rules),
        "http_access deny all",
        "cache deny all",
        "access_log none",
        "cache_log stdio:/dev/stderr",
        "pid_filename none",
        "pinger_enable off",
        "shutdown_lifetime 0 seconds",
    ]
    return "\n".join(lines) + "\n"


async def _docker(*args: str) -> None:
    rc, _, stderr = await run_docker(*args)
    if rc != 0:
        raise LocalSandboxError(f"docker {args[0]} {args[1]} failed: {stderr.strip()}")


def expiry_labels(role: str, lifetime_seconds: int) -> list[str]:
    """Return the labels that name a connector resource's role and when a sweep may remove it.

    lifetime_seconds is how long the work it serves may run; the slack is added here.
    """
    expires = int(time.time()) + lifetime_seconds + CONNECTOR_DOCKER_EXPIRY_SLACK_SECONDS
    return [
        "--label",
        f"{CONNECTOR_DOCKER_LABEL}={role}",
        "--label",
        f"{CONNECTOR_DOCKER_EXPIRES_LABEL}={expires}",
    ]


def _proxy_argv(name: str, rules: EgressRules, lifetime_seconds: int) -> list[str]:
    return [
        "run",
        "--detach",
        "--name",
        name,
        *expiry_labels("proxy", lifetime_seconds),
        "--network",
        LOCAL_SANDBOX_NETWORK,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        CONNECTOR_EGRESS_PROXY_MEMORY_LIMIT,
        "--pids-limit",
        str(CONNECTOR_EGRESS_PROXY_PIDS_LIMIT),
        "--env",
        f"{_CONFIG_ENV}={squid_config(rules)}",
        "--entrypoint",
        "sh",
        CONNECTOR_EGRESS_PROXY_IMAGE,
        "-c",
        f'printf "%s" "${_CONFIG_ENV}" > /tmp/squid.conf && '
        f"exec {CONNECTOR_EGRESS_PROXY_BINARY} -N -f /tmp/squid.conf",
    ]


def _proxy_env(proxy_name: str) -> dict[str, str]:
    url = f"http://{proxy_name}:{CONNECTOR_EGRESS_PROXY_PORT}"
    env = dict.fromkeys(_PROXY_ENV_NAMES, url)
    env.update(dict.fromkeys(_NO_PROXY_ENV_NAMES, ""))
    env[_NODE_PROXY_ENV] = "1"
    return env


@asynccontextmanager
async def egress_proxy(
    owner: str, rules: EgressRules, *, lifetime_seconds: int
) -> AsyncIterator[EgressProxy]:
    """Stand up an internal network and its proxy for one container, and tear both down after.

    lifetime_seconds is how long the container they serve may run, for their expiry labels.
    """
    network = f"{owner}-net"
    proxy = f"{owner}-proxy"
    await _docker(
        "network", "create", "--internal", *expiry_labels("egress", lifetime_seconds), network
    )
    try:
        await _docker(*_proxy_argv(proxy, rules, lifetime_seconds))
        try:
            await _docker("network", "connect", network, proxy)
            yield EgressProxy(network=network, env=_proxy_env(proxy))
        finally:
            await _docker("rm", "--force", proxy)
    finally:
        await _docker("network", "rm", network)


async def _expired(kind: str) -> list[str]:
    """Return the ids of this kind's connector resources whose expiry label has passed."""
    rc, stdout, stderr = await run_docker(
        kind,
        "ls",
        *(("--all",) if kind == "container" else ()),
        "--filter",
        f"label={CONNECTOR_DOCKER_EXPIRES_LABEL}",
        "--format",
        f'{{{{.ID}}}} {{{{.Label "{CONNECTOR_DOCKER_EXPIRES_LABEL}"}}}}',
    )
    if rc != 0:
        raise LocalSandboxError(f"docker {kind} ls failed: {stderr.strip()}")
    now = time.time()
    expired: list[str] = []
    for line in stdout.decode().splitlines():
        resource_id, _, expires = line.partition(" ")  # pragma: no mutate — an id has no space
        if expires.isdigit() and int(expires) < now:
            expired.append(resource_id)
    return expired


async def sweep_expired() -> None:
    """Remove the connector containers, then networks, a crashed process left past their expiry."""
    if containers := await _expired("container"):
        await _docker("rm", "--force", *containers)
    if networks := await _expired("network"):
        await _docker("network", "rm", *networks)
    if containers or networks:  # pragma: no mutate — only gates the log line
        log.info(
            f"{LogTag.SANDBOX} swept expired connector resources",
            containers=len(containers),
            networks=len(networks),
        )
