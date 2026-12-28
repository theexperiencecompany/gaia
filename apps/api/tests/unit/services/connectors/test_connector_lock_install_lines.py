"""The lock readers and the install lines built from them, against a lock directory the test writes."""

from collections.abc import Iterator
import hashlib
from pathlib import Path

import pytest

from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors import install, locks

_SCOPED = InstallPackage(manager=PackageManager.PIP, name="@scope/tool", version="1.0.0")
_PIP = InstallPackage(manager=PackageManager.PIP, name="Foo_Bar.baz", version="1.2")
_MARKER_CHARS = 24


@pytest.fixture
def lock_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(locks, "CONNECTOR_LOCK_DIR", tmp_path)
    locks._pip_lock.cache_clear()
    yield tmp_path
    locks._pip_lock.cache_clear()


def test_a_scoped_package_keeps_its_lock_under_a_flat_directory_name(lock_root: Path) -> None:
    assert locks.lock_dir(_SCOPED) == lock_root / "pip" / "@scope__tool"


def test_a_pip_pin_line_is_the_lowercased_name_with_every_separator_run_as_one_dash() -> None:
    assert locks.pip_pin_line(_PIP) == "foo-bar-baz==1.2"
    assert locks.pip_pin_line(_PIP.model_copy(update={"name": "a__b"})) == "a-b==1.2"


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
