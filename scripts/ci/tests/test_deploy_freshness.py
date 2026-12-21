"""deploy.sh freshness: only master's tip writes prod.

When several merges land at once, every run behind the tip must skip its
deploy (and its :latest promotion), or prod rolls back to an older commit
before the tip redeploys. A failed tip read must stop the step, never guess.
Only ``gh`` is stubbed.
"""

from __future__ import annotations

from pathlib import Path
import subprocess

SCRIPT = Path(__file__).parent.parent / "deploy.sh"
SHA = "a" * 40
NEWER = "b" * 40


def _freshness(
    tmp_path: Path, tip: str | None, **env: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(f"#!/bin/sh\necho {tip}\n" if tip else "#!/bin/sh\nexit 1\n")
    gh.chmod(0o755)
    out = tmp_path / "out"
    out.write_text("")
    proc = subprocess.run(
        ["bash", str(SCRIPT), "freshness"],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "GITHUB_OUTPUT": str(out),
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_SHA": SHA,
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    pairs = dict(line.split("=", 1) for line in out.read_text().splitlines())
    return proc, pairs


def test_the_tip_deploys(tmp_path: Path) -> None:
    proc, out = _freshness(tmp_path, SHA)
    assert proc.returncode == 0, proc.stderr
    assert out == {"tip": SHA, "stale": "false"}


def test_a_run_behind_the_tip_skips(tmp_path: Path) -> None:
    proc, out = _freshness(tmp_path, NEWER, FRESHNESS_WHAT="Web deploy")
    assert proc.returncode == 0, proc.stderr
    assert out == {"tip": NEWER, "stale": "true"}
    assert "Web deploy skipped, superseded" in proc.stdout


def test_a_failed_tip_read_stops_the_deploy(tmp_path: Path) -> None:
    proc, out = _freshness(tmp_path, None)
    assert proc.returncode != 0
    assert "Freshness check failed" in proc.stdout
    assert "stale" not in out


def test_an_explicit_deploy_dispatch_never_skips(tmp_path: Path) -> None:
    proc, out = _freshness(tmp_path, NEWER, FRESHNESS_BYPASS="true")
    assert proc.returncode == 0, proc.stderr
    assert out == {"stale": "false"}
