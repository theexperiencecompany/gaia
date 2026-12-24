"""deploy.sh unwedge decisions, driven through a stubbed ``gh``.

Regression for run 37507260357: its swarm deploy sat in ``waiting`` on the
production environment for three days although that environment has no
reviewers and no wait timer, so nothing could ever release it. It held
build.yml's master concurrency group the whole time, and every later push's
image build queued behind it and was cancelled by the next one — four merges
never reached production with every gate green.

Only ``gh`` and ``sleep`` are stubbed: the jq filters, the age arithmetic and the force-cancel
decision all run for real.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime
import json
import os
from pathlib import Path
import subprocess
import textwrap

SCRIPT = Path(__file__).parent.parent / "deploy.sh"
OWN_RUN = 1
LIMIT_SECS = 300


def ago(seconds: int) -> str:
    when = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=seconds)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def gate(reviewers: int = 0, wait_timer: int = 0) -> dict:
    return {
        "environment": {"name": "production"},
        "wait_timer": wait_timer,
        "reviewers": [{"type": "User", "reviewer": {"login": f"r{i}"}} for i in range(reviewers)],
    }


def job(name: str, status: str, started: str) -> dict:
    return {"name": name, "status": status, "started_at": started}


BACKEND = "trigger-build / trigger-deploy / deploy"


def waiting_job(started: str) -> dict:
    return job(BACKEND, "waiting", started)


# A deploy that is not needed is listed as completed under its caller's name.
WEB_SKIPPED = job("deploy-web", "completed", ago(0))
LINKS_SKIPPED = job("deploy-usercontent-worker", "completed", ago(0))
ALL_STARTED = [job(BACKEND, "in_progress", ago(0)), WEB_SKIPPED, LINKS_SKIPPED]


@dataclass
class Scenario:
    """What the stubbed GitHub API reports; None in place of data makes that request fail."""

    runs: dict[int, tuple[list[dict] | None, list[dict]]]
    listing_fails: bool = False
    # Status of a run whose force-cancel GitHub refuses; None accepts every cancel.
    refused_status: str | None = None
    # The jobs of the run doing the watching, unless `runs` holds it.
    own_jobs: list[dict] = field(default_factory=lambda: ALL_STARTED)
    watch: int = 600
    limit: int = LIMIT_SECS


@dataclass
class Outcome:
    proc: subprocess.CompletedProcess[str]
    posted: list[str]
    reaped: str | None


def run_unwedge(tmp_path: Path, scenario: Scenario) -> Outcome:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if not scenario.listing_fails:
        listing = {"workflow_runs": [{"id": run_id} for run_id in scenario.runs]}
        (tmp_path / "runs.json").write_text(json.dumps(listing))
    for run_id, (pending, jobs) in scenario.runs.items():
        if pending is not None:
            (tmp_path / f"pending-{run_id}.json").write_text(json.dumps(pending))
        (tmp_path / f"jobs-{run_id}.json").write_text(json.dumps({"jobs": jobs}))

    own = tmp_path / f"jobs-{OWN_RUN}.json"
    if not own.exists():
        own.write_text(json.dumps({"jobs": scenario.own_jobs}))

    stub = textwrap.dedent(
        f"""\
        #!/usr/bin/env bash
        set -uo pipefail
        url=""; jq_filter=""; method="GET"
        while [[ $# -gt 0 ]]; do
          case "$1" in
            api) ;;
            --jq) jq_filter="$2"; shift ;;
            -X) method="$2"; shift ;;
            *) [[ -z "$url" ]] && url="$1" ;;
          esac
          shift
        done
        if [[ "$method" == "POST" ]]; then
          [[ -z "{scenario.refused_status or ""}" ]] || {{ echo "HTTP 409" >&2; exit 1; }}
          echo "$url" >> "{tmp_path}/posted"
          jq '.jobs |= map(.status = "completed" | .name |= sub(" / deploy$"; ""))' \\
            "{tmp_path}/jobs-$(sed -E 's#.*/runs/([0-9]+)/.*#\\1#' <<< "$url").json" > "{tmp_path}/t"
          mv -f "{tmp_path}/t" "{tmp_path}/jobs-$(sed -E 's#.*/runs/([0-9]+)/.*#\\1#' <<< "$url").json"
          exit 0
        fi
        if [[ "$url" =~ /runs/[0-9]+$ ]]; then
          echo "{scenario.refused_status or ""}"
          exit 0
        fi
        id=$(sed -E 's#.*/runs/([0-9]+)/.*#\\1#' <<< "$url")
        case "$url" in
          */pending_deployments) src="{tmp_path}/pending-$id.json" ;;
          */jobs*) src="{tmp_path}/jobs-$id.json" ;;
          *actions/runs\\?*) src="{tmp_path}/runs.json" ;;
          *) echo "unexpected gh api $url" >&2; exit 1 ;;
        esac
        [[ -f "$src" ]] || {{ echo "HTTP 502: $url" >&2; exit 1; }}
        jq -r "${{jq_filter:-.}}" < "$src"
        """
    )
    gh = bin_dir / "gh"
    gh.write_text(stub)
    gh.chmod(0o755)

    # A minute-long nap: every job in the scenario has then waited that much longer.
    sleep = bin_dir / "sleep"
    sleep.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            echo "$1" >> "{tmp_path}/slept"
            for f in "{tmp_path}"/jobs-*.json; do
              jq '.jobs |= map(.started_at |= ((fromdateiso8601 - 61) | todateiso8601))' "$f" > "$f.tmp"
              mv -f "$f.tmp" "$f"
            done
            """
        )
    )
    sleep.chmod(0o755)

    output = tmp_path / "github_output"
    output.touch()
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": os.environ.get("HOME", "/tmp"),
        "GITHUB_REPOSITORY": "theexperiencecompany/gaia",
        "GITHUB_RUN_ID": str(OWN_RUN),
        "GITHUB_OUTPUT": str(output),
        "STUCK_LIMIT_SECS": str(scenario.limit),
        "UNWEDGE_WATCH_SECS": str(scenario.watch),
    }
    proc = subprocess.run(
        ["bash", str(SCRIPT), "unwedge"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    posted_file = tmp_path / "posted"
    posted = posted_file.read_text().split() if posted_file.exists() else []
    reaped = [
        line.removeprefix("reaped=")
        for line in output.read_text().splitlines()
        if line.startswith("reaped=")
    ]
    return Outcome(proc, posted, reaped[-1] if reaped else None)


def cancel_url(run_id: int) -> str:
    return f"repos/theexperiencecompany/gaia/actions/runs/{run_id}/force-cancel"


def test_unreleasable_gate_past_limit_is_force_cancelled(tmp_path: Path) -> None:
    out = run_unwedge(tmp_path, Scenario({37507260357: ([gate()], [waiting_job(ago(3 * 86400))])}))
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == [cancel_url(37507260357)]
    assert out.reaped == "37507260357"
    assert "::warning::" in out.proc.stderr


def test_gate_with_reviewers_is_a_real_approval_and_left_alone(tmp_path: Path) -> None:
    out = run_unwedge(
        tmp_path, Scenario({42: ([gate(reviewers=1)], [waiting_job(ago(3 * 86400))])})
    )
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == []
    assert out.reaped == ""


def test_gate_with_wait_timer_is_left_alone(tmp_path: Path) -> None:
    out = run_unwedge(
        tmp_path, Scenario({42: ([gate(wait_timer=30)], [waiting_job(ago(3 * 86400))])})
    )
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == []


def test_a_young_wedge_is_watched_until_it_crosses_the_limit(tmp_path: Path) -> None:
    """The run's own deploy can get stuck after the last merge, so nothing later would look."""
    out = run_unwedge(
        tmp_path,
        Scenario(
            {
                OWN_RUN: (
                    [gate()],
                    [job(BACKEND, "waiting", ago(LIMIT_SECS - 60)), WEB_SKIPPED, LINKS_SKIPPED],
                )
            }
        ),
    )
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == [cancel_url(OWN_RUN)]
    assert (tmp_path / "slept").exists()


def test_it_stops_watching_once_every_deploy_has_started(tmp_path: Path) -> None:
    out = run_unwedge(tmp_path, Scenario({}))
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.reaped == ""
    assert not (tmp_path / "slept").exists()


def test_a_deploy_that_never_starts_ends_the_watch_without_a_failure(tmp_path: Path) -> None:
    waiting_in_line = [job(BACKEND, "pending", ago(0)), WEB_SKIPPED, LINKS_SKIPPED]
    out = run_unwedge(tmp_path, Scenario({}, own_jobs=waiting_in_line, watch=0))
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == []
    assert "the next merge looks again" in out.proc.stderr


def test_a_run_whose_web_deploy_is_writing_is_not_cut_off(tmp_path: Path) -> None:
    jobs = [waiting_job(ago(86400)), job("deploy-web / deploy-production", "in_progress", ago(60))]
    out = run_unwedge(tmp_path, Scenario({42: ([gate()], jobs)}))
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == []


def test_failed_listing_fails_loud(tmp_path: Path) -> None:
    out = run_unwedge(tmp_path, Scenario({}, listing_fails=True))
    assert out.proc.returncode != 0
    assert "OK" not in out.proc.stdout


def test_reap_is_reported_even_when_a_later_request_fails(tmp_path: Path) -> None:
    out = run_unwedge(
        tmp_path,
        Scenario({8: ([gate()], [waiting_job(ago(86400))]), 9: (None, [waiting_job(ago(86400))])}),
    )
    assert out.proc.returncode != 0
    assert out.posted == [cancel_url(8)]
    assert out.reaped == "8"


def test_a_run_that_ends_before_its_cancel_is_no_failure(tmp_path: Path) -> None:
    out = run_unwedge(
        tmp_path, Scenario({42: ([gate()], [waiting_job(ago(86400))])}, refused_status="completed")
    )
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.reaped == ""


def test_a_refused_cancel_of_a_waiting_run_fails_loud(tmp_path: Path) -> None:
    out = run_unwedge(
        tmp_path, Scenario({42: ([gate()], [waiting_job(ago(86400))])}, refused_status="waiting")
    )
    assert out.proc.returncode != 0
    assert out.reaped == ""


def test_waiting_run_without_a_deployment_gate_is_left_alone(tmp_path: Path) -> None:
    out = run_unwedge(tmp_path, Scenario({42: ([], [waiting_job(ago(3 * 86400))])}))
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == []


def test_only_the_wedged_run_is_reaped_among_several(tmp_path: Path) -> None:
    out = run_unwedge(
        tmp_path,
        Scenario(
            {
                7: ([gate(reviewers=2)], [waiting_job(ago(86400))]),
                8: ([gate()], [waiting_job(ago(86400))]),
            }
        ),
    )
    assert out.proc.returncode == 0, out.proc.stderr
    assert out.posted == [cancel_url(8)]
    assert out.reaped == "8"
