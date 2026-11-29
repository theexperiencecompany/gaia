"""The self-host egress proxy's allowlist reads hosts exactly as E2B's does, and allows nothing else."""

import re

import pytest

from app.constants.connectors import CONNECTOR_EGRESS_PROXY_IMAGE
from app.services.connectors.docker_egress import (
    EgressProxy,
    egress_proxy,
    host_pattern,
    squid_config,
    sweep_expired,
)
from app.services.sandbox.local_sandbox import LocalSandboxError
from tests.unit.services.connectors.conftest import FROZEN_NOW, FakeDocker


@pytest.mark.parametrize(
    ("host", "matches", "misses"),
    [
        (
            "api.github.com",
            ["api.github.com", "API.GITHUB.COM"],
            ["xapi.github.com", "api.github.com.evil.io"],
        ),
        ("*.resend.com", ["api.resend.com", "a.b.resend.com"], ["resend.com", "evilresend.com"]),
    ],
)
def test_a_host_pattern_matches_the_host_and_nothing_that_merely_contains_it(
    host: str, matches: list[str], misses: list[str]
) -> None:
    pattern = re.compile(host_pattern(host), re.IGNORECASE)

    assert all(pattern.search(name) for name in matches)
    assert not any(pattern.search(name) for name in misses)


def test_the_config_tunnels_only_to_listed_hosts_on_443_and_never_by_reverse_dns() -> None:
    config = squid_config(("api.github.com",))

    assert r"acl allowed_hosts dstdom_regex -n -i ^api\.github\.com$" in config
    assert "http_access allow connect_method https_port allowed_hosts" in config
    assert config.index("http_access allow") < config.index("http_access deny all")
    assert "fetch_method" not in config


def test_an_install_proxy_also_lets_apt_fetch_plain_http_from_the_registries_only() -> None:
    config = squid_config(("deb.debian.org",), plain_http=True)

    assert "acl fetch_method method GET HEAD" in config
    assert "http_access allow fetch_method http_port allowed_hosts" in config
    assert config.index("http_access allow fetch_method") < config.index("http_access deny all")


def test_a_call_with_no_hosts_gets_a_proxy_that_allows_nothing() -> None:
    config = squid_config(())

    assert "http_access allow" not in config
    assert "http_access deny all" in config


_LOCKDOWN = (
    "http_access deny all\n"
    "cache deny all\n"
    "access_log none\n"
    "cache_log stdio:/dev/stderr\n"
    "pid_filename none\n"
    "pinger_enable off\n"
    "shutdown_lifetime 0 seconds\n"
)


def test_the_install_proxy_config_is_exactly_what_squid_reads() -> None:
    config = squid_config(("deb.debian.org", "*.npmjs.org"), plain_http=True)

    assert config == (
        "http_port 3128\n"
        "acl connect_method method CONNECT\n"
        "acl https_port port 443\n"
        r"acl allowed_hosts dstdom_regex -n -i ^deb\.debian\.org$ ^.+\.npmjs\.org$"
        "\n"
        "http_access allow connect_method https_port allowed_hosts\n"
        "acl fetch_method method GET HEAD\n"
        "acl http_port port 80\n"
        "http_access allow fetch_method http_port allowed_hosts\n" + _LOCKDOWN
    )


def test_a_proxy_with_no_hosts_is_exactly_the_lockdown() -> None:
    assert squid_config((), plain_http=True) == (
        "http_port 3128\nacl connect_method method CONNECT\nacl https_port port 443\n" + _LOCKDOWN
    )


_EXPIRES = f"gaia.connector.expires={FROZEN_NOW + 420}"
_PROXY_URL = "http://c1-proxy:3128"


def _proxy_run(hosts: tuple[str, ...], *, plain_http: bool) -> list[str]:
    return [
        "run",
        "--detach",
        "--name",
        "c1-proxy",
        "--label",
        "gaia.connector=proxy",
        "--label",
        _EXPIRES,
        "--network",
        "gaia-sandbox",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        "256m",
        "--pids-limit",
        "64",
        "--env",
        f"SQUID_CONF={squid_config(hosts, plain_http=plain_http)}",
        "--entrypoint",
        "sh",
        CONNECTOR_EGRESS_PROXY_IMAGE,
        "-c",
        'printf "%s" "$SQUID_CONF" > /tmp/squid.conf && '
        "exec /usr/sbin/squid-gnutls -N -f /tmp/squid.conf",
    ]


async def test_a_container_gets_its_own_internal_network_and_proxy_both_removed_after(
    fake_docker: FakeDocker,
) -> None:
    async with egress_proxy("c1", ("api.github.com",), lifetime_seconds=360) as egress:
        during = len(fake_docker.spawned)

    assert egress == EgressProxy(
        network="c1-net",
        env={
            "HTTPS_PROXY": _PROXY_URL,
            "https_proxy": _PROXY_URL,
            "HTTP_PROXY": _PROXY_URL,
            "http_proxy": _PROXY_URL,
            "NO_PROXY": "",
            "no_proxy": "",
            "NODE_USE_ENV_PROXY": "1",
        },
    )
    assert fake_docker.commands() == [
        ["network", "create", "--internal", "--label", "gaia.connector=egress"]
        + ["--label", _EXPIRES, "c1-net"],
        _proxy_run(("api.github.com",), plain_http=False),
        ["network", "connect", "c1-net", "c1-proxy"],
        ["rm", "--force", "c1-proxy"],
        ["network", "rm", "c1-net"],
    ]
    assert during == 3


async def test_an_install_proxy_also_allows_plain_http(fake_docker: FakeDocker) -> None:
    async with egress_proxy("c1", ("deb.debian.org",), lifetime_seconds=360, plain_http=True):
        pass

    assert fake_docker.commands()[1] == _proxy_run(("deb.debian.org",), plain_http=True)


async def test_a_proxy_that_fails_to_start_still_removes_its_network(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("run", "--detach", rc=125, stderr="no such image\n")

    with pytest.raises(LocalSandboxError) as failed:
        async with egress_proxy("c1", (), lifetime_seconds=360):
            pytest.fail("the body never runs without a proxy")

    assert str(failed.value) == "docker run --detach failed: no such image"
    assert fake_docker.commands()[-1] == ["network", "rm", "c1-net"]


async def test_a_proxy_that_cannot_join_the_network_is_removed_with_it(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("network", "connect", rc=1, stderr="gone")

    with pytest.raises(LocalSandboxError):
        async with egress_proxy("c1", (), lifetime_seconds=360):
            pytest.fail("the body never runs without a connected proxy")

    assert fake_docker.commands()[-2:] == [
        ["rm", "--force", "c1-proxy"],
        ["network", "rm", "c1-net"],
    ]


_LS_FORMAT = '{{.ID}} {{.Label "gaia.connector.expires"}}'


async def test_a_sweep_removes_only_what_is_past_its_expiry(fake_docker: FakeDocker) -> None:
    fake_docker.answer(
        "container",
        "ls",
        stdout=f"old1 {FROZEN_NOW - 1}\nnow1 {FROZEN_NOW}\nnew1 {FROZEN_NOW + 1}\nodd1 \nold2 5\n",
    )
    fake_docker.answer("network", "ls", stdout=f"net1 {FROZEN_NOW - 60}\n")

    await sweep_expired()

    assert fake_docker.commands() == [
        ["container", "ls", "--all", "--filter", "label=gaia.connector.expires"]
        + ["--format", _LS_FORMAT],
        ["rm", "--force", "old1", "old2"],
        ["network", "ls", "--filter", "label=gaia.connector.expires", "--format", _LS_FORMAT],
        ["network", "rm", "net1"],
    ]


async def test_a_sweep_with_nothing_expired_removes_nothing(fake_docker: FakeDocker) -> None:
    fake_docker.answer("container", "ls", stdout=f"new1 {FROZEN_NOW + 1}\n")

    await sweep_expired()

    assert [args[:2] for args in fake_docker.commands()] == [["container", "ls"], ["network", "ls"]]


async def test_a_sweep_that_cannot_list_says_which_kind(fake_docker: FakeDocker) -> None:
    fake_docker.answer("network", "ls", rc=1, stderr="daemon down\n")

    with pytest.raises(LocalSandboxError) as failed:
        await sweep_expired()

    assert str(failed.value) == "docker network ls failed: daemon down"
