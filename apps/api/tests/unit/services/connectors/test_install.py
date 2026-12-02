"""The install script's shape and hosts, and its checksum gate and step markers run for real in a local bash."""

import hashlib
from pathlib import Path
import shutil
import subprocess

import pytest

from app.constants.connectors import (
    CONNECTOR_INSTALL_MARKER_DIR,
    CONNECTOR_NODE_SHA256,
    CONNECTOR_NODE_VERSION,
    NODE_DIST_HOSTS,
    NPM_REGISTRY_HOSTS,
    PIP_REGISTRY_HOSTS,
)
from app.models.connector_packages import (
    CpuArch,
    InstallPackage,
    PackageManager,
)
from app.services.connectors.install import (
    install_hosts,
    install_is_open,
    install_ran,
    install_script,
)

_SHA = "a" * 64


def _binary(
    url: str = "https://github.com/o/r/releases/download/v1/tool.tar.gz",
    name: str = "tool",
    sha256: str = _SHA,
    archive_member: str | None = "tool_dir/bin/tool",
    arch: CpuArch | None = None,
) -> InstallPackage:
    return InstallPackage(
        manager=PackageManager.BINARY,
        name=name,
        version="1.0.0",
        url=url,
        sha256=sha256,
        archive_member=archive_member,
        arch=arch,
    )


def _pkg(manager: PackageManager, name: str, version: str = "1.2.3") -> InstallPackage:
    return InstallPackage(manager=manager, name=name, version=version)


# A stand-in that records how it was called instead of installing anything.
_RECORD = 'echo "$(basename "$0") $*" >> "$HOME/ran.log"'
# A curl stand-in that "downloads" known bytes, so the real sha256sum gate runs offline.
_CURL_PRINTING = 'while [ "$1" != "-o" ]; do shift; done\nprintf {body} > "$2"'


def _fake_tools(tmp_path: Path, tools: dict[str, str]) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in tools.items():
        tool = bin_dir / name
        tool.write_text(f"#!/bin/bash\n{body}\n")
        tool.chmod(0o755)


def _bash(script: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run an install script as this user, its step markers under tmp_path instead of /usr/local."""
    return subprocess.run(
        ["bash", "-c", script.replace(CONNECTOR_INSTALL_MARKER_DIR, str(tmp_path / "installed"))],
        env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin:/sbin", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )


def _ran(tmp_path: Path) -> list[str]:
    log = tmp_path / "ran.log"
    return log.read_text().splitlines() if log.exists() else []


def test_install_hosts_cover_each_manager_once_and_sorted() -> None:
    hosts = install_hosts(
        [
            _pkg(PackageManager.PIP, "httpie"),
            _pkg(PackageManager.PIP, "rich"),
            _binary(url="https://dl.example.org/tool"),
        ]
    )

    assert hosts == tuple(sorted({*PIP_REGISTRY_HOSTS, "dl.example.org"}))


def test_npm_reaches_nodejs_org_for_the_pinned_node_and_never_apt() -> None:
    hosts = set(install_hosts([_pkg(PackageManager.NPM, "@scope/cli")]))

    assert hosts == {*NPM_REGISTRY_HOSTS, *NODE_DIST_HOSTS}


def test_npm_packages_install_after_the_pinned_node_for_each_cpu() -> None:
    lines = install_script([_pkg(PackageManager.NPM, "wrangler")]).splitlines()

    node_check = next(i for i, line in enumerate(lines) if '--version)" = v' in line)
    assert f"v{CONNECTOR_NODE_VERSION}" in lines[node_check]
    assert node_check < lines.index("npm install -g --no-fund --no-audit wrangler@1.2.3")
    for dist_arch in ("x64", "arm64"):
        tarball = f"node-v{CONNECTOR_NODE_VERSION}-linux-{dist_arch}.tar.gz"
        assert any(tarball in line and line.startswith("curl ") for line in lines)
    assert sum("sha256sum -c -" in line for line in lines) == 2


def test_a_github_release_binary_reaches_the_asset_hosts_it_redirects_to() -> None:
    hosts = install_hosts([_binary()])

    assert "github.com" in hosts
    assert "release-assets.githubusercontent.com" in hosts


# The script's last line: it says so on stdout once any step really ran.
_RAN_LINE = "[ -z \"${gaia_install_ran:-}\" ] || echo 'gaia-connector-install: ran'"


def test_no_packages_reach_no_hosts_and_install_nothing() -> None:
    assert install_hosts([]) == ()
    assert install_script([]).splitlines() == [
        "set -euo pipefail",
        "export DEBIAN_FRONTEND=noninteractive",
        _RAN_LINE,
    ]


def test_each_manager_installs_exactly_its_pinned_versions() -> None:
    script = install_script(
        [
            _pkg(PackageManager.APT, "jq", "1.6-2.1"),
            _pkg(PackageManager.NPM, "@railway/cli", "3.17.0"),
            _pkg(PackageManager.PIP, "httpie", "3.2.4"),
        ]
    )

    lines = script.splitlines()
    assert lines[0] == "set -euo pipefail"
    assert "apt-get install -y --no-install-recommends jq=1.6-2.1" in lines
    assert "npm install -g --no-fund --no-audit @railway/cli@3.17.0" in lines
    assert "python3 -m pip install --no-input --no-cache-dir httpie==3.2.4" in lines


def test_a_binary_url_with_shell_metacharacters_stays_one_quoted_word() -> None:
    url = "https://dl.example.org/a;rm -rf $HOME/tool"
    script = install_script([_binary(url=url, archive_member=None)])

    assert f"'{url}'" in script


@pytest.mark.parametrize(
    ("url", "unpack"),
    [
        ("https://dl.example.org/t.tar.gz", "tar -xzf"),
        ("https://dl.example.org/t.tgz", "tar -xzf"),
        ("https://dl.example.org/t.zip", "unzip -q"),
    ],
)
def test_an_archive_member_is_unpacked_by_its_archive_kind(url: str, unpack: str) -> None:
    script = install_script([_binary(url=url, archive_member="bin/tool")])

    assert unpack in script
    assert 'install -m 0755 "$work"/bin/tool /usr/local/bin/tool' in script


def test_an_archive_member_on_an_unknown_archive_kind_is_refused() -> None:
    with pytest.raises(ValueError, match=r"\.tar\.gz, \.tgz or \.zip"):
        install_script([_binary(url="https://dl.example.org/t.tar.xz")])


def test_a_binary_name_must_be_a_bare_executable_name() -> None:
    with pytest.raises(ValueError, match="bare executable name"):
        install_script([_binary(name="bin/tool")])


@pytest.mark.skipif(shutil.which("sha256sum") is None, reason="needs coreutils sha256sum")
def test_a_checksum_mismatch_fails_the_install_before_anything_is_installed(
    tmp_path: Path,
) -> None:
    _fake_tools(tmp_path, {"curl": _CURL_PRINTING.format(body="tampered")})
    past_the_gate = tmp_path / "past-the-gate"
    expected = hashlib.sha256(b"the real release").hexdigest()
    script = install_script(
        [_binary(url="https://dl.example.org/tool", sha256=expected, archive_member=None)]
    )
    script = script.replace("install -m 0755", f"touch {past_the_gate} && install -m 0755")

    ran = _bash(script, tmp_path)

    assert ran.returncode != 0
    assert "FAILED" in ran.stdout + ran.stderr
    assert not past_the_gate.exists()


@pytest.mark.skipif(shutil.which("sha256sum") is None, reason="needs coreutils sha256sum")
def test_a_matching_checksum_passes_the_gate(tmp_path: Path) -> None:
    _fake_tools(tmp_path, {"curl": _CURL_PRINTING.format(body="genuine")})
    past_the_gate = tmp_path / "past-the-gate"
    script = install_script(
        [
            _binary(
                url="https://dl.example.org/tool",
                sha256=hashlib.sha256(b"genuine").hexdigest(),
                archive_member=None,
            )
        ]
    )
    install_line = next(line for line in script.splitlines() if line.startswith("install "))
    script = script.replace(install_line, f"touch {past_the_gate}")
    # The stand-in installs nothing, so drop the check that the executable landed.
    script = "\n".join(line for line in script.splitlines() if not line.startswith("[ -x "))

    ran = _bash(script, tmp_path)

    assert ran.returncode == 0, ran.stderr
    assert past_the_gate.exists()


def test_a_binary_for_another_cpu_is_skipped_and_the_install_fails_naming_the_gap(
    tmp_path: Path,
) -> None:
    _fake_tools(tmp_path, {"uname": "echo aarch64"})
    script = install_script([_binary(arch=CpuArch.AMD64)])

    ran = _bash(script, tmp_path)

    assert ran.returncode != 0
    assert "no tool build for aarch64" in ran.stderr
    # Skipped before any download: the amd64 build never ran on this CPU.
    assert "curl" not in ran.stderr


def test_each_arch_build_runs_only_on_its_own_cpu() -> None:
    script = install_script([_binary(arch=CpuArch.AMD64), _binary(arch=CpuArch.ARM64)])

    assert 'if [ "$(uname -m)" = x86_64 ]; then' in script
    assert 'if [ "$(uname -m)" = aarch64 ]; then' in script
    assert script.count("[ -x /usr/local/bin/tool ]") == 1


def test_the_apt_index_is_fetched_once_before_the_first_apt_install(tmp_path: Path) -> None:
    _fake_tools(tmp_path, {"apt-get": _RECORD})
    script = install_script(
        [_pkg(PackageManager.APT, "jq", "1.6-2.1"), _pkg(PackageManager.APT, "zip", "3.0-13")]
    )

    ran = _bash(script, tmp_path)

    assert ran.returncode == 0, ran.stderr
    assert _ran(tmp_path) == [
        "apt-get update",
        "apt-get install -y --no-install-recommends jq=1.6-2.1",
        "apt-get install -y --no-install-recommends zip=3.0-13",
    ]


def test_a_runner_whose_template_installed_a_superset_installs_nothing_again(
    tmp_path: Path,
) -> None:
    _fake_tools(tmp_path, {"apt-get": _RECORD, "python3": _RECORD})
    jq = _pkg(PackageManager.APT, "jq", "1.6-2.1")
    httpie = _pkg(PackageManager.PIP, "httpie", "3.2.4")
    template = install_script(
        [jq, _pkg(PackageManager.APT, "zip", "3.0-13"), httpie, _pkg(PackageManager.PIP, "rich")]
    )
    assert _bash(template, tmp_path).returncode == 0
    assert [line.split()[-1] for line in _ran(tmp_path)] == [
        "update",
        "jq=1.6-2.1",
        "zip=3.0-13",
        "httpie==3.2.4",
        "rich==1.2.3",
    ]
    (tmp_path / "ran.log").unlink()

    ran = _bash(install_script([httpie, jq]), tmp_path)

    assert ran.returncode == 0, ran.stderr
    assert _ran(tmp_path) == []


def test_apt_reaches_only_the_debian_and_ubuntu_archives() -> None:
    assert install_hosts([_pkg(PackageManager.APT, "jq")]) == (
        "archive.ubuntu.com",
        "deb.debian.org",
        "security.debian.org",
        "security.ubuntu.com",
    )


def test_each_package_installs_in_its_own_step_apt_then_npm_then_pip() -> None:
    lines = install_script(
        [
            _pkg(PackageManager.PIP, "c", "3.0"),
            _pkg(PackageManager.APT, "jq", "1.6"),
            _pkg(PackageManager.NPM, "a", "1.0"),
            _pkg(PackageManager.APT, "curl", "7.0"),
            _pkg(PackageManager.NPM, "b", "2.0"),
            _pkg(PackageManager.PIP, "d", "4.0"),
        ]
    ).splitlines()

    assert [line for line in lines if " install " in line] == [
        "apt-get install -y --no-install-recommends jq=1.6",
        "apt-get install -y --no-install-recommends curl=7.0",
        "npm install -g --no-fund --no-audit a@1.0",
        "npm install -g --no-fund --no-audit b@2.0",
        "python3 -m pip install --no-input --no-cache-dir c==3.0",
        "python3 -m pip install --no-input --no-cache-dir d==4.0",
    ]


def _once(step: str) -> str:
    marker = f"{CONNECTOR_INSTALL_MARKER_DIR}/{hashlib.sha256(step.encode()).hexdigest()[:24]}"
    return (
        f"if [ ! -e {marker} ]; then\n{step}\n"
        f"mkdir -p {CONNECTOR_INSTALL_MARKER_DIR} && touch {marker}\ngaia_install_ran=1\nfi\n"
    )


def test_an_npm_install_is_exactly_the_pinned_node_per_cpu_then_the_package() -> None:
    version = CONNECTOR_NODE_VERSION

    def node_for(machine: str, dist_arch: str) -> str:
        url = f"https://nodejs.org/dist/v{version}/node-v{version}-linux-{dist_arch}.tar.gz"
        step = (
            'work="$(mktemp -d)"\n'
            f'curl -fsSL --proto =https --tlsv1.2 -o "$work/download" {url}\n'
            f"echo '{CONNECTOR_NODE_SHA256[dist_arch]}  '\"$work/download\" | sha256sum -c -\n"
            "rm -rf /usr/local/lib/node_modules/npm\n"
            'tar -xzf "$work/download" -C /usr/local --strip-components=1 --no-same-owner\n'
            'rm -rf "$work"'
        )
        return f'if [ "$(uname -m)" = {machine} ]; then\n' + _once(step) + "fi\n"

    assert install_script([_pkg(PackageManager.NPM, "wrangler")]) == (
        "set -euo pipefail\n"
        "export DEBIAN_FRONTEND=noninteractive\n"
        + node_for("x86_64", "x64")
        + node_for("aarch64", "arm64")
        + f'[ "$(/usr/local/bin/node --version)" = v{version} ] || '
        '{ echo "no node build for $(uname -m)" >&2; exit 1; }\n'
        "ln -sfn node_modules /usr/local/lib/node\n"
        + _once("npm install -g --no-fund --no-audit wrangler@1.2.3")
        + f"{_RAN_LINE}\n"
    )


def test_a_binary_url_with_no_host_is_refused() -> None:
    with pytest.raises(ValueError) as refused:
        install_hosts([_binary(url="https:///tool")])

    assert str(refused.value) == "binary package 'tool' has a url with no host"


_GLAB = InstallPackage(
    manager=PackageManager.SCRIPT,
    name="glab",
    version="1.46.1",
    commands=["curl -fsSL https://example.com/glab.sh -o glab.sh", "bash glab.sh"],
)


def test_a_script_runs_its_commands_once_in_a_scratch_directory_of_its_own() -> None:
    step = (
        '(\ncd "$(mktemp -d)"\ncurl -fsSL https://example.com/glab.sh -o glab.sh\nbash glab.sh\n)'
    )

    assert install_script([_GLAB]) == (
        "set -euo pipefail\nexport DEBIAN_FRONTEND=noninteractive\n"
        + _once(step)
        + f"{_RAN_LINE}\n"
    )


def test_a_script_runs_after_every_package_it_may_build_on() -> None:
    lines = install_script([_GLAB, _pkg(PackageManager.PIP, "httpie")]).splitlines()

    assert lines.index("bash glab.sh") > next(
        index for index, line in enumerate(lines) if "pip install" in line
    )


def test_a_script_names_no_install_host_and_opens_the_install_network() -> None:
    assert install_hosts([_GLAB]) == ()
    assert install_is_open([_GLAB, _pkg(PackageManager.PIP, "httpie")]) is True
    assert install_is_open([_pkg(PackageManager.PIP, "httpie")]) is False
    assert install_is_open([]) is False


def test_the_script_says_it_ran_only_when_a_step_did(tmp_path: Path) -> None:
    """Run the real script twice in bash: the second run finds its marker and stays silent."""
    marker_dir = tmp_path / "installed"
    script = install_script([_GLAB.model_copy(update={"commands": ["echo building"]})]).replace(
        CONNECTOR_INSTALL_MARKER_DIR, str(marker_dir)
    )

    first = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    second = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)

    assert first.stdout.splitlines() == ["building", "gaia-connector-install: ran"]
    assert (install_ran(first.stdout), install_ran(second.stdout)) == (True, False)
    assert second.stdout == ""


def test_a_script_command_that_fails_fails_the_install_and_leaves_no_marker(tmp_path: Path) -> None:
    marker_dir = tmp_path / "installed"
    failing = _GLAB.model_copy(update={"commands": ["false", "echo unreachable"]})
    script = install_script([failing]).replace(CONNECTOR_INSTALL_MARKER_DIR, str(marker_dir))

    ran = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)

    assert ran.returncode != 0
    assert "unreachable" not in ran.stdout
    assert not marker_dir.exists()
