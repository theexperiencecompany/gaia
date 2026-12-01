"""The install phase of a connector runner: one root bash script, and the hosts it reaches.

The script is the same on both backends: E2B runs it in a sandbox and keeps the result
as a snapshot, the docker runner bakes it into a cached image. It runs before any secret
is present, so nothing it installs can read the user's key at install time.
"""

from collections.abc import Sequence
from enum import StrEnum
import hashlib
import posixpath
import shlex
from urllib.parse import urlsplit

from app.constants.connectors import (
    APT_REGISTRY_HOSTS,
    BINARY_REDIRECT_HOSTS,
    CONNECTOR_BINARY_DIR,
    CONNECTOR_INSTALL_MARKER_DIR,
    CONNECTOR_NODE_PREFIX,
    CONNECTOR_NODE_SHA256,
    CONNECTOR_NODE_VERSION,
    CONNECTOR_NPM_LOCK_ROOT,
    NODE_DIST_HOSTS,
    NPM_REGISTRY_HOSTS,
    PIP_REGISTRY_HOSTS,
)
from app.models.connector_models import CpuArch, InstallPackage, PackageManager
from app.services.connectors.locks import (
    NPM_PACKAGE_JSON,
    NPM_PACKAGE_LOCK,
    npm_lock,
    pip_lock,
)

_UNAME_MACHINE = {CpuArch.AMD64: "x86_64", CpuArch.ARM64: "aarch64"}
_NODE_DIST_ARCH = {CpuArch.AMD64: "x64", CpuArch.ARM64: "arm64"}

_SCRIPT_HEADER = ("set -euo pipefail", "export DEBIAN_FRONTEND=noninteractive")
# A step's marker is named by its lines' hash: any change to what it installs runs it again.
_MARKER_CHARS = 24
# Printed once a step really ran, so a runner knows the sandbox now holds an install worth keeping.
_RAN_SENTINEL = "gaia-connector-install: ran"
_RAN_FLAG = "gaia_install_ran"
# The apt index is fetched by the first apt step that runs, not once per package.
_APT_UPDATE_ONCE = '[ -n "${apt_updated:-}" ] || { apt-get update; apt_updated=1; }'


class _ArchiveKind(StrEnum):
    TAR_GZ = "tar_gz"
    ZIP = "zip"


_ARCHIVE_SUFFIXES = (
    (".tar.gz", _ArchiveKind.TAR_GZ),
    (".tgz", _ArchiveKind.TAR_GZ),
    (".zip", _ArchiveKind.ZIP),
)


def install_hosts(packages: Sequence[InstallPackage]) -> tuple[str, ...]:
    """Return every host the install script may reach, sorted and without repeats."""
    hosts: set[str] = set()
    for package in packages:
        match package.manager:
            case PackageManager.NPM:
                hosts.update(NPM_REGISTRY_HOSTS, NODE_DIST_HOSTS)
            case PackageManager.PIP:
                hosts.update(PIP_REGISTRY_HOSTS)
            case PackageManager.APT:
                hosts.update(APT_REGISTRY_HOSTS)
            case PackageManager.BINARY:
                host = _binary_url_host(package)
                hosts.update((host, *BINARY_REDIRECT_HOSTS.get(host, ())))
            case PackageManager.SCRIPT:
                # Its commands download from wherever they name: see install_is_open.
                pass
    return tuple(sorted(hosts))


def install_is_open(packages: Sequence[InstallPackage]) -> bool:
    """Say whether the install phase needs the open network: a script's downloads are its own."""
    return any(package.manager is PackageManager.SCRIPT for package in packages)


def install_ran(stdout: str) -> bool:
    """Say whether the install script ran a step, read from its output; False when every marker was there."""
    return _RAN_SENTINEL in stdout


def install_script(packages: Sequence[InstallPackage]) -> str:
    """Return the bash script that installs every package as root, failing on the first error.

    One step per package, each skipped when its marker shows a runner already ran it, so the
    connector template (every catalog package) and one connector's own script share markers.
    """
    by_manager = {
        manager: list({p.model_dump_json(): p for p in packages if p.manager is manager}.values())
        for manager in PackageManager
    }
    lines = list(_SCRIPT_HEADER)
    for package in by_manager[PackageManager.APT]:
        spec = shlex.quote(f"{package.name}={package.version}")
        lines += _once([_APT_UPDATE_ONCE, f"apt-get install -y --no-install-recommends {spec}"])
    if npm := by_manager[PackageManager.NPM]:
        lines += _node_lines()
    for package in npm:
        lines += _once(_npm_lines(package))
    for package in by_manager[PackageManager.PIP]:
        lines += _once(_pip_lines(package))
    binaries = by_manager[PackageManager.BINARY]
    for package in binaries:
        lines += _for_arch(package.arch, _once(_binary_lines(package)))
    for executable in dict.fromkeys(p.name for p in binaries):
        # A spec listing no build for this runner's CPU must fail here, not at the call.
        target = shlex.quote(f"{CONNECTOR_BINARY_DIR}/{executable}")
        lines.append(
            f'[ -x {target} ] || {{ echo "no {executable} build for $(uname -m)" >&2; exit 1; }}'
        )
    # Last, so a script may use what the package managers installed.
    for package in by_manager[PackageManager.SCRIPT]:
        lines += _once(_script_lines(package))
    lines.append(f'[ -z "${{{_RAN_FLAG}:-}}" ] || echo {shlex.quote(_RAN_SENTINEL)}')
    return "\n".join(lines) + "\n"


def _script_lines(package: InstallPackage) -> list[str]:
    """Run a script's commands in a subshell of their own scratch directory."""
    return ["(", 'cd "$(mktemp -d)"', *package.commands, ")"]


def _npm_lines(package: InstallPackage) -> list[str]:
    """Install a catalog package from its lock with npm ci, and a drafted one by its version alone."""
    lock = npm_lock(package)
    if lock is None:
        spec = shlex.quote(f"{package.name}@{package.version}")
        return [f"npm install -g --no-fund --no-audit {spec}"]
    root = f"{CONNECTOR_NPM_LOCK_ROOT}/{package.name.replace('/', '__')}"
    module = f"{root}/node_modules/{package.name}"
    lib_link = f"{CONNECTOR_NODE_PREFIX}/lib/node_modules/{package.name}"
    lines = [
        f"mkdir -p {shlex.quote(root)}",
        *_heredoc(shlex.quote(f"{root}/{NPM_PACKAGE_JSON}"), lock.package_json),
        *_heredoc(shlex.quote(f"{root}/{NPM_PACKAGE_LOCK}"), lock.package_lock),
        f"npm ci --prefix {shlex.quote(root)} --no-fund --no-audit",
        # require() finds the package as it does after npm install -g.
        f"mkdir -p {shlex.quote(posixpath.dirname(lib_link))}",
        f"ln -sfn {shlex.quote(module)} {shlex.quote(lib_link)}",
    ]
    for executable, path in lock.bins.items():
        target = shlex.quote(posixpath.normpath(f"{module}/{path}"))
        link = shlex.quote(f"{CONNECTOR_BINARY_DIR}/{executable}")
        lines += [f"chmod +x {target}", f"ln -sfn {target} {link}"]
    return lines


def _pip_lines(package: InstallPackage) -> list[str]:
    """Install a catalog package from its hashed requirements, and a drafted one by its version alone."""
    requirements = pip_lock(package)
    if requirements is None:
        spec = shlex.quote(f"{package.name}=={package.version}")
        return [f"python3 -m pip install --no-input --no-cache-dir {spec}"]
    return [
        'requirements="$(mktemp)"',
        *_heredoc('"$requirements"', requirements),
        "python3 -m pip install --no-input --no-cache-dir --require-hashes --no-deps "
        '-r "$requirements"',
        'rm -f "$requirements"',
    ]


def _heredoc(target: str, text: str) -> list[str]:
    """Write text verbatim to a shell-quoted target; the delimiter is the text's own hash."""
    delimiter = f"GAIA_LOCK_{hashlib.sha256(text.encode()).hexdigest()[:_MARKER_CHARS]}"
    return [f"cat > {target} <<'{delimiter}'", text.removesuffix("\n"), delimiter]


def _once(step: list[str]) -> list[str]:
    """Run a step unless its marker exists, and leave the marker once it succeeded."""
    digest = hashlib.sha256("\n".join(step).encode()).hexdigest()[:_MARKER_CHARS]
    marker = shlex.quote(f"{CONNECTOR_INSTALL_MARKER_DIR}/{digest}")
    return [
        f"if [ ! -e {marker} ]; then",
        *step,
        f"mkdir -p {shlex.quote(CONNECTOR_INSTALL_MARKER_DIR)} && touch {marker}",
        f"{_RAN_FLAG}=1",
        "fi",
    ]


def _node_lines() -> list[str]:
    """Install the pinned Node for this runner's CPU into /usr/local, replacing the base image's."""
    lines: list[str] = []
    for arch, dist_arch in _NODE_DIST_ARCH.items():
        url = (
            f"https://nodejs.org/dist/v{CONNECTOR_NODE_VERSION}/"
            f"node-v{CONNECTOR_NODE_VERSION}-linux-{dist_arch}.tar.gz"
        )
        lines += _for_arch(
            arch,
            _once(
                [
                    *_download_lines(url, CONNECTOR_NODE_SHA256[dist_arch]),
                    f"rm -rf {CONNECTOR_NODE_PREFIX}/lib/node_modules/npm",
                    f'tar -xzf "$work/download" -C {CONNECTOR_NODE_PREFIX} '
                    "--strip-components=1 --no-same-owner",
                    'rm -rf "$work"',
                ]
            ),
        )
    node = f"{CONNECTOR_NODE_PREFIX}/bin/node"
    return [
        *lines,
        f'[ "$({node} --version)" = v{CONNECTOR_NODE_VERSION} ] || '
        '{ echo "no node build for $(uname -m)" >&2; exit 1; }',
        # require() searches $PREFIX/lib/node, so an SDK script finds what npm -g installed.
        f"ln -sfn node_modules {CONNECTOR_NODE_PREFIX}/lib/node",
    ]


def _download_lines(url: str, sha256: str) -> list[str]:
    """Download url into "$work/download" over https, failing the script on a checksum mismatch."""
    return [
        'work="$(mktemp -d)"',
        f'curl -fsSL --proto =https --tlsv1.2 -o "$work/download" {shlex.quote(url)}',
        f'echo {shlex.quote(f"{sha256}  ")}"$work/download" | sha256sum -c -',
    ]


def _for_arch(arch: CpuArch | None, lines: list[str]) -> list[str]:
    """Wrap lines so they run only on the runner CPU they are built for."""
    if arch is None:
        return lines
    machine = shlex.quote(_UNAME_MACHINE[arch])
    return [f'if [ "$(uname -m)" = {machine} ]; then', *lines, "fi"]


def _binary_url_host(package: InstallPackage) -> str:
    url, _ = _binary_source(package)
    host = urlsplit(url).hostname
    if not host:
        raise ValueError(f"binary package {package.name!r} has a url with no host")
    return host


def _binary_source(package: InstallPackage) -> tuple[str, str]:
    """Return a binary package's url and sha256, refusing one that lacks either."""
    # The model already requires both for a binary package; this only narrows the types.
    if package.url is None or package.sha256 is None:  # pragma: no mutate
        raise ValueError(  # pragma: no mutate
            f"binary package {package.name!r} needs a url and a sha256"  # pragma: no mutate
        )
    return package.url, package.sha256


def _binary_lines(package: InstallPackage) -> list[str]:
    """Download, checksum, unpack and install one binary; a checksum mismatch fails the script."""
    url, sha256 = _binary_source(package)
    executable = package.name
    if posixpath.basename(executable) != executable:
        raise ValueError(f"binary package name {executable!r} must be a bare executable name")
    target = shlex.quote(f"{CONNECTOR_BINARY_DIR}/{executable}")
    lines = _download_lines(url, sha256)
    if package.archive_member is None:
        lines.append(f'install -m 0755 "$work/download" {target}')
    else:
        member = shlex.quote(package.archive_member)
        match _archive_kind(url):
            case _ArchiveKind.TAR_GZ:
                lines.append(f'tar -xzf "$work/download" -C "$work" -- {member}')
            case _ArchiveKind.ZIP:
                lines.append(f'unzip -q "$work/download" {member} -d "$work"')
        lines.append(f'install -m 0755 "$work"/{member} {target}')
    lines.append('rm -rf "$work"')
    return lines


def _archive_kind(url: str) -> _ArchiveKind:
    path = urlsplit(url).path.lower()
    for suffix, kind in _ARCHIVE_SUFFIXES:
        if path.endswith(suffix):
            return kind
    raise ValueError(f"archive_member needs a .tar.gz, .tgz or .zip url, got {url!r}")
