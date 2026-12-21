"""browser.sh locate: the browser slice runs with both engines and the proxy, or not at all.

A scenario that skipped for want of an engine would read as a pass, so a missing
Chrome or Obscura, or a Fortress that fails its checksum, must fail the step,
naming which. Chrome is a stub on PATH; the Obscura binary is a file where the
obscura-bin build stage would have exported it; the Fortress and Caddy releases
are tarballs served from file:// URLs, checked against the digests they are pinned to.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile

SCRIPT = Path(__file__).parent.parent / "browser.sh"

CHROME_STUB = """\
#!/usr/bin/env bash
echo "Google Chrome 999.0.0.0"
"""
FORTRESS_STUB = """\
#!/usr/bin/env bash
exec "$(dirname "$0")/chrome" "$@"
"""
CADDY_STUB = """\
#!/usr/bin/env bash
echo "v2.10.2"
"""
# curl that hands back a corrupt Fortress archive the first $CORRUPT_FORTRESS
# times, as a dropped connection did, then the real one; it counts every Fortress fetch.
CURL_WRAPPER = """\
#!/usr/bin/env bash
case "$*" in
  *"$FORTRESS_RELEASE_URL"*)
    echo x >> "$FORTRESS_FETCHES"
    if [ "$(wc -l < "$FORTRESS_FETCHES")" -le "$CORRUPT_FORTRESS" ]; then
      while [ "$1" != "-o" ]; do shift; done
      echo "truncated" > "$2"
      exit 0
    fi
    ;;
esac
exec {real} "$@"
"""


def _executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _caddy_release(tmp_path: Path) -> tuple[str, str]:
    """Return a Caddy release tarball's file:// URL and its sha512."""
    stub = tmp_path / "release" / "caddy"
    stub.parent.mkdir()
    _executable(stub, CADDY_STUB)
    archive = tmp_path / "release" / "caddy.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(stub, arcname="caddy")
    return archive.as_uri(), hashlib.sha512(archive.read_bytes()).hexdigest()


def _fortress_release(tmp_path: Path) -> tuple[str, str]:
    """Return a Fortress release tarball's file:// URL and its sha256, laid out as the release is."""
    stub = tmp_path / "fortress-release" / "tilion"
    stub.parent.mkdir()
    _executable(stub, FORTRESS_STUB)
    archive = tmp_path / "fortress-release" / "fortress.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(stub, arcname="fortress-v156/tilion")
    return archive.as_uri(), hashlib.sha256(archive.read_bytes()).hexdigest()


def _locate(
    tmp_path: Path,
    *,
    chrome: bool,
    obscura: bool,
    caddy_sha512: str | None = None,
    fortress_sha256: str | None = None,
    corrupt_fortress: int = 0,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Only what the script runs besides the engines: a host's own Chrome must not be found.
    tools = ("bash", "dirname", "sed", "uname", "rm", "sha256sum", "sha512sum", "tar", "wc")
    for tool in (*tools, "gzip", "mkdir"):
        found = shutil.which(tool)
        assert found is not None
        (bin_dir / tool).symlink_to(found)
    real_curl = shutil.which("curl")
    assert real_curl is not None
    _executable(bin_dir / "curl", CURL_WRAPPER.format(real=real_curl))
    if chrome:
        _executable(bin_dir / "google-chrome", CHROME_STUB)
    runner_temp = tmp_path / "runner"
    (runner_temp / "obscura").mkdir(parents=True)
    if obscura:
        _executable(runner_temp / "obscura" / "obscura", "#!/usr/bin/env bash\n")
    github_env = tmp_path / "github_env"
    github_env.touch()
    release_url, release_sha512 = _caddy_release(tmp_path)
    fortress_url, fortress_sha256_pinned = _fortress_release(tmp_path)
    env = {
        "PATH": str(bin_dir),
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_ENV": str(github_env),
        "HOME": os.environ.get("HOME", str(tmp_path)),
        "CADDY_RELEASE_URL": release_url,
        "CADDY_SHA512": caddy_sha512 or release_sha512,
        "FORTRESS_RELEASE_URL": fortress_url,
        "FORTRESS_SHA256": fortress_sha256 or fortress_sha256_pinned,
        "FORTRESS_FETCHES": str(tmp_path / "fortress-fetches"),
        "CORRUPT_FORTRESS": str(corrupt_fortress),
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), "locate"], env=env, capture_output=True, text=True, check=False
    )
    return result, github_env


def test_both_engines_are_published_to_the_job(tmp_path: Path) -> None:
    result, github_env = _locate(tmp_path, chrome=True, obscura=True)

    assert result.returncode == 0, result.stderr
    published = dict(line.split("=", 1) for line in github_env.read_text().splitlines())
    assert published["CHROMIUM_BIN"] == str(tmp_path / "bin" / "google-chrome")
    # Fortress stays off for the stack: only its identity test launches it, from FORTRESS_BIN.
    assert "BROWSER_HOST_FORTRESS" not in published
    # Fortress's launcher, unpacked out of the release's versioned top directory.
    assert published["FORTRESS_BIN"] == str(tmp_path / "runner" / "fortress" / "tilion")
    assert published["OBSCURA_BIN"] == str(tmp_path / "runner" / "obscura" / "obscura")
    assert published["CADDY_BIN"] == str(tmp_path / "runner" / "caddy" / "caddy")


def test_a_caddy_release_that_fails_its_checksum_is_never_published(tmp_path: Path) -> None:
    result, github_env = _locate(tmp_path, chrome=True, obscura=True, caddy_sha512="0" * 128)

    assert result.returncode != 0
    assert "does not match its pinned" in result.stdout + result.stderr
    assert "CADDY_BIN" not in github_env.read_text()


def test_a_missing_obscura_fails_naming_where_it_looked(tmp_path: Path) -> None:
    result, github_env = _locate(tmp_path, chrome=True, obscura=False)

    assert result.returncode != 0
    assert "no Obscura binary" in result.stdout + result.stderr
    assert github_env.read_text() == ""


def test_a_fortress_release_that_fails_its_checksum_is_never_published(tmp_path: Path) -> None:
    result, github_env = _locate(tmp_path, chrome=True, obscura=True, fortress_sha256="0" * 64)

    assert result.returncode != 0
    assert re.search(
        r"fortress \S+ does not match its pinned sha256", result.stdout + result.stderr
    )
    assert "FORTRESS_BIN" not in github_env.read_text()


def test_a_missing_chrome_fails(tmp_path: Path) -> None:
    result, github_env = _locate(tmp_path, chrome=False, obscura=True)

    assert result.returncode != 0
    assert "google-chrome is not on this runner" in result.stdout + result.stderr
    assert github_env.read_text() == ""


def _fortress_fetches(tmp_path: Path) -> int:
    return len((tmp_path / "fortress-fetches").read_text().splitlines())


def test_a_fortress_download_that_arrives_corrupt_is_fetched_and_verified_again(
    tmp_path: Path,
) -> None:
    # Four merge-queue ejections (9-11 Nov) were this 278 MB archive failing a pin it matches.
    result, github_env = _locate(tmp_path, chrome=True, obscura=True, corrupt_fortress=1)

    assert result.returncode == 0, result.stderr
    assert _fortress_fetches(tmp_path) == 2
    assert "::warning::" in result.stderr
    assert "FORTRESS_BIN=" in github_env.read_text()


def test_a_fortress_download_corrupt_every_time_fails_after_three_tries(tmp_path: Path) -> None:
    result, github_env = _locate(tmp_path, chrome=True, obscura=True, corrupt_fortress=99)

    assert result.returncode != 0
    assert _fortress_fetches(tmp_path) == 3
    assert re.search(
        r"fortress \S+ does not match its pinned sha256", result.stdout + result.stderr
    )
    assert "FORTRESS_BIN" not in github_env.read_text()


PNPM_STUB = """\
#!/usr/bin/env bash
echo "$*" >> "$PNPM_CALLS"
if [ "$(wc -l < "$PNPM_CALLS")" -le "$PNPM_FAILURES" ]; then
  echo "E: Failed to fetch libasound2t64 404 Not Found (call $(wc -l < "$PNPM_CALLS" | tr -d ' '))" >&2
  exit 100
fi
"""


def _install_chromium(
    tmp_path: Path, *, failures: int
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("bash", "dirname", "sed", "wc", "tr", "sleep"):
        found = shutil.which(tool)
        assert found is not None
        (bin_dir / tool).symlink_to(found)
    _executable(bin_dir / "pnpm", PNPM_STUB)
    calls = tmp_path / "pnpm-calls"
    env = {
        "PATH": str(bin_dir),
        "PNPM_CALLS": str(calls),
        "PNPM_FAILURES": str(failures),
        "INSTALL_RETRY_SECONDS": "0",
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), "install-chromium"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, calls.read_text().splitlines() if calls.exists() else []


def test_a_chromium_install_that_fails_once_is_run_again(tmp_path: Path) -> None:
    # The Ubuntu mirror 404ed a package its index still named (run 139875169011).
    result, calls = _install_chromium(tmp_path, failures=1)

    assert result.returncode == 0, result.stderr
    assert calls == ["exec e2e-web install chromium --with-deps"] * 2
    assert "::warning::" in result.stderr


def test_a_chromium_install_that_always_fails_fails_after_three_tries(tmp_path: Path) -> None:
    result, calls = _install_chromium(tmp_path, failures=99)

    assert result.returncode != 0
    assert len(calls) == 3
    assert "404 Not Found (call 3)" in result.stdout + result.stderr


API_DIR = Path(__file__).resolve().parents[3] / "apps" / "api"


def _needs_playwright_chromium(*args: str) -> bool:
    result = subprocess.run(
        ["bash", str(SCRIPT), "needs-playwright-chromium", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    return result.returncode == 0


def test_a_render_test_needs_the_playwright_chromium_shell() -> None:
    assert _needs_playwright_chromium("tests/integration/render/test_process_chromium.py::test_x")
    assert _needs_playwright_chromium("-q", str(API_DIR / "tests/integration/render"))


def test_a_directory_holding_the_render_tests_needs_the_shell() -> None:
    # An unnormalised path, as `mise test:one ../api/tests` hands it on.
    assert _needs_playwright_chromium(str(API_DIR / "../api/tests/integration"))


def test_tests_outside_render_need_no_shell() -> None:
    assert not _needs_playwright_chromium("tests/conftest.py", str(API_DIR / "tests/unit"))
    assert not _needs_playwright_chromium("-k", "render", "tests/integration/render/missing.py")
    assert not _needs_playwright_chromium()
