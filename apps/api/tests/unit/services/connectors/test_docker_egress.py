"""The self-host egress proxy's allowlist reads hosts exactly as E2B's does, and allows nothing else."""

import ipaddress
import re

import pytest

from app.constants.connectors import (
    CONNECTOR_EGRESS_PROXY_IMAGE,
    CONNECTOR_NON_PUBLIC_RANGES,
)
from app.services.connectors.docker_egress import (
    EgressProxy,
    EgressRules,
    egress_proxy,
    host_pattern,
    squid_config,
    sweep_expired,
)
from app.services.sandbox.local_sandbox import LocalSandboxError
from app.utils.url_safety import NEVER_DIALED_RANGES, _assert_ip_public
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
    config = squid_config(EgressRules(("api.github.com",)))

    assert r"acl allowed_hosts dstdom_regex -n -i ^api\.github\.com$" in config
    assert "http_access allow connect_method https_port allowed_hosts" in config
    assert config.index("http_access allow") < config.index("http_access deny all")
    assert "fetch_method" not in config


def test_an_install_proxy_also_lets_apt_fetch_plain_http_from_the_registries_only() -> None:
    config = squid_config(EgressRules(("deb.debian.org",), plain_http=True))

    assert "acl fetch_method method GET HEAD" in config
    assert "http_access allow fetch_method http_port allowed_hosts" in config
    assert config.index("http_access allow fetch_method") < config.index("http_access deny all")


def test_a_call_with_no_hosts_gets_a_proxy_that_allows_nothing() -> None:
    config = squid_config(EgressRules(()))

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
    config = squid_config(EgressRules(("deb.debian.org", "*.npmjs.org"), plain_http=True))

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
    assert squid_config(EgressRules((), plain_http=True)) == (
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
        f"SQUID_CONF={squid_config(EgressRules(hosts, plain_http=plain_http))}",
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
    async with egress_proxy("c1", EgressRules(("api.github.com",)), lifetime_seconds=360) as egress:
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
    async with egress_proxy(
        "c1", EgressRules(("deb.debian.org",), plain_http=True), lifetime_seconds=360
    ):
        pass

    assert fake_docker.commands()[1] == _proxy_run(("deb.debian.org",), plain_http=True)


async def test_a_proxy_that_fails_to_start_still_removes_its_network(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("run", "--detach", rc=125, stderr="no such image\n")

    with pytest.raises(LocalSandboxError) as failed:
        async with egress_proxy("c1", EgressRules(()), lifetime_seconds=360):
            pytest.fail("the body never runs without a proxy")

    assert str(failed.value) == "docker run --detach failed: no such image"
    assert fake_docker.commands()[-1] == ["network", "rm", "c1-net"]


async def test_a_proxy_that_cannot_join_the_network_is_removed_with_it(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("network", "connect", rc=1, stderr="gone")

    with pytest.raises(LocalSandboxError):
        async with egress_proxy("c1", EgressRules(()), lifetime_seconds=360):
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


def _denied(ranges: tuple[str, ...]) -> str:
    return f"acl denied_addresses dst {' '.join(ranges)}\nhttp_access deny denied_addresses\n"


def test_a_script_install_proxy_reaches_any_host_but_never_a_non_public_address() -> None:
    config = squid_config(
        EgressRules((), plain_http=True, any_host=True, denied_ranges=CONNECTOR_NON_PUBLIC_RANGES)
    )

    assert config == (
        "http_port 3128\n"
        "acl connect_method method CONNECT\n"
        "acl https_port port 443\n"
        f"{_denied(CONNECTOR_NON_PUBLIC_RANGES)}"
        "http_access allow connect_method https_port\n"
        "acl fetch_method method GET HEAD\n"
        "acl http_port port 80\n"
        "http_access allow fetch_method http_port\n" + _LOCKDOWN
    )


def test_denied_ranges_are_refused_before_any_host_is_let_through() -> None:
    hosts = ("gitlab.com", "gitlab.mycompany.com")

    config = squid_config(EgressRules(hosts, denied_ranges=NEVER_DIALED_RANGES))

    assert config == (
        "http_port 3128\n"
        "acl connect_method method CONNECT\n"
        "acl https_port port 443\n"
        f"{_denied(NEVER_DIALED_RANGES)}"
        r"acl allowed_hosts dstdom_regex -n -i ^gitlab\.com$ ^gitlab\.mycompany\.com$"
        "\n"
        "http_access allow connect_method https_port allowed_hosts\n" + _LOCKDOWN
    )


def test_rules_with_no_denied_range_name_no_address_acl() -> None:
    assert "denied_addresses" not in squid_config(EgressRules(("api.github.com",)))


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "fd00:ec2::254", "fe80::1", "0.0.0.1", "::"]
)
def test_the_never_dialed_ranges_hold_every_metadata_and_link_local_address(address: str) -> None:
    ip = ipaddress.ip_address(address)

    assert any(ip in ipaddress.ip_network(net) for net in NEVER_DIALED_RANGES)


@pytest.mark.parametrize("address", ["10.0.0.5", "192.168.1.10", "127.0.0.1", "::1", "fd00::1"])
def test_the_never_dialed_ranges_leave_a_lan_address_reachable(address: str) -> None:
    ip = ipaddress.ip_address(address)

    assert not any(ip in ipaddress.ip_network(net) for net in NEVER_DIALED_RANGES)


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "127.0.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.1",
        "198.18.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fd00::1",
        "fe80::1",
    ],
)
def test_the_refused_ranges_cover_every_address_the_ssrf_guard_calls_non_public(
    address: str,
) -> None:
    ip = ipaddress.ip_address(address)
    with pytest.raises(ValueError, match="non-public"):
        _assert_ip_public(ip)

    assert any(ip in ipaddress.ip_network(net) for net in CONNECTOR_NON_PUBLIC_RANGES)


def test_no_refused_range_swallows_a_public_address() -> None:
    for net in CONNECTOR_NON_PUBLIC_RANGES:
        network = ipaddress.ip_network(net)
        assert not network[0].is_global and not network[-1].is_global, net
    for public in ("8.8.8.8", "1.1.1.1", "140.82.112.3", "2606:4700:4700::1111"):
        ip = ipaddress.ip_address(public)
        assert not any(ip in ipaddress.ip_network(net) for net in CONNECTOR_NON_PUBLIC_RANGES)
