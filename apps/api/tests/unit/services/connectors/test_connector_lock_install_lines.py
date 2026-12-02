"""The lock readers and the install lines built from them, against a lock directory the test writes."""

from collections.abc import Iterator
import hashlib
import json
from pathlib import Path
import posixpath
import shlex

import pytest

from app.constants.connectors import (
    CONNECTOR_BINARY_DIR,
    CONNECTOR_NODE_PREFIX,
    CONNECTOR_NPM_LOCK_ROOT,
)
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors import install, locks
from app.services.connectors.locks import NpmLock

_SCOPED = InstallPackage(manager=PackageManager.NPM, name="@scope/tool", version="1.0.0")
_PLAIN = InstallPackage(manager=PackageManager.NPM, name="tool", version="1.0.0")
_PIP = InstallPackage(manager=PackageManager.PIP, name="Foo_Bar.baz", version="1.2")
_MARKER_CHARS = 24


@pytest.fixture
def lock_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(locks, "CONNECTOR_LOCK_DIR", tmp_path)
    locks._npm_lock.cache_clear()
    locks._pip_lock.cache_clear()
    yield tmp_path
    locks._npm_lock.cache_clear()
    locks._pip_lock.cache_clear()


def _write_npm_lock(
    root: Path, package: InstallPackage, entry: dict[str, object]
) -> tuple[str, str]:
    directory = root / "npm" / package.name.replace("/", "__")
    directory.mkdir(parents=True)
    package_json = json.dumps({"dependencies": {package.name: package.version}})
    package_lock = json.dumps(
        {"packages": {"": {"name": "root"}, f"node_modules/{package.name}": entry}}
    )
    (directory / "package.json").write_text(package_json)
    (directory / "package-lock.json").write_text(package_lock)
    return package_json, package_lock


def test_a_scoped_package_keeps_its_lock_under_a_flat_directory_name(lock_root: Path) -> None:
    assert locks.lock_dir(_SCOPED) == lock_root / "npm" / "@scope__tool"


def test_a_pip_pin_line_is_the_lowercased_name_with_every_separator_run_as_one_dash() -> None:
    assert locks.pip_pin_line(_PIP) == "foo-bar-baz==1.2"
    assert locks.pip_pin_line(_PIP.model_copy(update={"name": "a__b"})) == "a-b==1.2"


def test_an_npm_lock_returns_both_files_and_the_executable_named_for_the_unscoped_package(
    lock_root: Path,
) -> None:
    package_json, package_lock = _write_npm_lock(
        lock_root, _SCOPED, {"version": "1.0.0", "bin": "dist/cli.js"}
    )

    assert locks.npm_lock(_SCOPED) == NpmLock(
        package_json=package_json, package_lock=package_lock, bins={"tool": "dist/cli.js"}
    )


def test_an_unscoped_package_names_its_executable_after_itself(lock_root: Path) -> None:
    _write_npm_lock(lock_root, _PLAIN, {"version": "1.0.0", "bin": "cli.js"})

    lock = locks.npm_lock(_PLAIN)

    assert lock is not None
    assert lock.bins == {"tool": "cli.js"}


def test_an_npm_lock_keeps_every_executable_a_package_lists(lock_root: Path) -> None:
    _write_npm_lock(lock_root, _PLAIN, {"version": "1.0.0", "bin": {"a": "x.js", "b": "y.js"}})

    lock = locks.npm_lock(_PLAIN)

    assert lock is not None
    assert lock.bins == {"a": "x.js", "b": "y.js"}


def test_an_npm_lock_for_another_version_is_not_used(lock_root: Path) -> None:
    _write_npm_lock(lock_root, _PLAIN, {"version": "2.0.0"})

    assert locks.npm_lock(_PLAIN) is None


def test_an_npm_package_with_no_lock_file_has_none(lock_root: Path) -> None:
    assert locks.npm_lock(_PLAIN) is None


def test_a_pip_lock_is_its_requirements_when_they_pin_the_exact_version(lock_root: Path) -> None:
    directory = lock_root / "pip" / "Foo_Bar.baz"
    directory.mkdir(parents=True)
    text = "foo-bar-baz==1.2 \\\n    --hash=sha256:abc\n"
    (directory / "requirements.txt").write_text(text)

    assert locks.pip_lock(_PIP) == text


def test_a_pip_lock_that_pins_another_version_is_not_used(lock_root: Path) -> None:
    directory = lock_root / "pip" / "Foo_Bar.baz"
    directory.mkdir(parents=True)
    (directory / "requirements.txt").write_text("foo-bar-baz==9.9 \\\n    --hash=sha256:abc\n")

    assert locks.pip_lock(_PIP) is None


def test_a_pip_package_with_no_requirements_file_has_none(lock_root: Path) -> None:
    assert locks.pip_lock(_PIP) is None


def test_a_heredoc_writes_the_text_without_its_trailing_newline_under_its_own_hash() -> None:
    digest = hashlib.sha256(b"a\n").hexdigest()[:_MARKER_CHARS]
    delimiter = f"GAIA_LOCK_{digest}"

    assert install._heredoc("TARGET", "a\n") == [f"cat > TARGET <<'{delimiter}'", "a", delimiter]
    assert install._heredoc("TARGET", "b")[1] == "b"


def test_an_npm_package_installs_from_its_lock_and_links_each_executable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = NpmLock(package_json="{pj}\n", package_lock="{pl}\n", bins={"tool": "dist/cli.js"})
    monkeypatch.setattr(install, "npm_lock", lambda _: lock)
    root = f"{CONNECTOR_NPM_LOCK_ROOT}/@scope__tool"
    module = f"{root}/node_modules/@scope/tool"
    lib_link = f"{CONNECTOR_NODE_PREFIX}/lib/node_modules/@scope/tool"
    target = posixpath.normpath(f"{module}/dist/cli.js")

    assert install._npm_lines(_SCOPED) == [
        f"mkdir -p {shlex.quote(root)}",
        *install._heredoc(shlex.quote(f"{root}/package.json"), "{pj}\n"),
        *install._heredoc(shlex.quote(f"{root}/package-lock.json"), "{pl}\n"),
        f"npm ci --prefix {shlex.quote(root)} --no-fund --no-audit",
        f"mkdir -p {shlex.quote(posixpath.dirname(lib_link))}",
        f"ln -sfn {shlex.quote(module)} {shlex.quote(lib_link)}",
        f"chmod +x {shlex.quote(target)}",
        f"ln -sfn {shlex.quote(target)} {shlex.quote(f'{CONNECTOR_BINARY_DIR}/tool')}",
    ]


def test_a_pip_package_installs_from_a_temp_requirements_file_with_hashes_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(install, "pip_lock", lambda _: "foo==1 \\\n  --hash=sha256:abc\n")

    assert install._pip_lines(_PIP) == [
        'requirements="$(mktemp)"',
        *install._heredoc('"$requirements"', "foo==1 \\\n  --hash=sha256:abc\n"),
        "python3 -m pip install --no-input --no-cache-dir --require-hashes --no-deps "
        '-r "$requirements"',
        'rm -f "$requirements"',
    ]
