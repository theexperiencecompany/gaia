"""test_impact.py: the rules that decide how narrow a PR's test run may be.

Every test here names a way the selector could hand back a run that is too
narrow — the one failure mode that reads as a green PR on a broken tree:

* a change to a `scripts/ci/` script that reshapes the environment (services,
  sidecar, parallelism, image digests) left the recorded map trusted, so the
  selection was computed against a suite that no longer exists;
* `unit-b` re-ran the files `unit-a` owns, because the slice's `--ignore`
  flags were invisible to the selector — and counted them in its own `total`,
  so the 30% ALL_THRESHOLD was measured against the wrong denominator;
* the map artifact was resolved by its run's `head_branch` STRING, so a fork
  PR from a branch it named "master" could publish the map that decides which
  of our tests run against its own diff.

The selection rules that were already covered live in
apps/api/tests/unit/ci/test_test_impact.py; this file covers what the
consolidation added.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType
from typing import Any

from github_fake import FakeGitHub, Reply, Request
import pytest

CI = Path(__file__).resolve().parent.parent
SCRIPT = CI / "test_impact.py"


def _load() -> ModuleType:
    # Loaded by path: a hyphen-free name still is not importable from here,
    # and the script is not part of any package.
    spec = importlib.util.spec_from_file_location("test_impact_cli", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ti = _load()


# ── suite config: anything shaping the environment widens to ALL ─────────────


@pytest.mark.parametrize(
    "path",
    [
        # Not test_impact.py itself: these are the OTHER scripts in the
        # directory, each of which decides something the map cannot see.
        "scripts/ci/test-services.sh",
        ".github/actions/setup-python-test-env/action.yml",
        ".github/workflows/ci.yml",
    ],
)
def test_every_environment_shaping_file_is_suite_config(path: str) -> None:
    assert ti.is_suite_config(path), f"{path} must invalidate the map"


def test_a_ci_script_change_widens_the_selection_to_all(tmp_path: Path) -> None:
    ids, reason, _, _ = ti.select_tests(
        ["scripts/ci/test-services.sh"],
        {"app/alpha.py": ["tests/unit/test_alpha.py::test_a"]},
        {"tests/unit/test_alpha.py": ["tests/unit/test_alpha.py::test_a"]},
        repo_root=tmp_path,
        scope=ti.SliceScope.of(),
    )
    assert ids == [ti.ALL_MARKER]
    assert "test-suite config changed" in reason


def test_an_unrelated_script_outside_scripts_ci_is_not_suite_config() -> None:
    # The widening is scoped: scripts/dev and scripts/test do not shape the
    # lane's environment, and treating them as config would run everything on
    # every tooling tweak.
    assert not ti.is_suite_config("scripts/dev/verify-lanes.json")


# ── a slice honours its own exclusions ───────────────────────────────────────


# The repo root, the map's source-file index, and its test-file index.
TwoSliceSuite = tuple[Path, dict[str, Any], dict[str, Any]]


@pytest.fixture
def two_slice_suite(tmp_path: Path) -> TwoSliceSuite:
    """Return a map shaped like unit-a's directories plus the rest of unit-b's."""
    files = {
        "app/svc.py": ["tests/unit/services/test_svc.py::test_a"],
        "app/util.py": ["tests/unit/util/test_util.py::test_a"],
    }
    test_files = {
        "tests/unit/services/test_svc.py": [
            f"tests/unit/services/test_svc.py::test_{i}" for i in range(6)
        ],
        "tests/unit/util/test_util.py": [
            f"tests/unit/util/test_util.py::test_{i}" for i in range(4)
        ],
    }
    for rel in test_files:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("")
    return tmp_path, files, test_files


UNIT_B_PATHS = ["tests/unit"]
UNIT_B_IGNORE = ["tests/unit/services"]


def test_unit_b_does_not_rerun_a_file_unit_a_owns(two_slice_suite: TwoSliceSuite) -> None:
    root, files, test_files = two_slice_suite
    ids, _, _, _ = ti.select_tests(
        ["apps/api/app/svc.py"],
        files,
        test_files,
        repo_root=root,
        scope=ti.SliceScope.of(paths=UNIT_B_PATHS, exclude=UNIT_B_IGNORE),
    )
    # app/svc.py's only tests live in unit-a's directory, so unit-b runs none.
    assert ids == []


def test_a_changed_test_file_in_the_excluded_directory_is_dropped(
    two_slice_suite: TwoSliceSuite,
) -> None:
    root, files, test_files = two_slice_suite
    ids, _, _, _ = ti.select_tests(
        ["apps/api/tests/unit/services/test_svc.py"],
        files,
        test_files,
        repo_root=root,
        scope=ti.SliceScope.of(paths=UNIT_B_PATHS, exclude=UNIT_B_IGNORE),
    )
    assert ids == []


def test_the_total_denominator_excludes_the_other_slices_tests(
    two_slice_suite: TwoSliceSuite,
) -> None:
    root, files, test_files = two_slice_suite
    _, _, _, total = ti.select_tests(
        ["apps/api/app/util.py"],
        files,
        test_files,
        repo_root=root,
        scope=ti.SliceScope.of(paths=UNIT_B_PATHS, exclude=UNIT_B_IGNORE),
    )
    # 4 of unit-b's own, not the 10 both directories hold: the ALL_THRESHOLD
    # is a fraction of what THIS slice runs.
    assert total == 4


def test_without_the_exclusions_the_same_change_selects_the_other_slices_tests(
    two_slice_suite: TwoSliceSuite,
) -> None:
    # The control: same inputs, no exclusions — this is the behaviour the
    # --exclude plumbing exists to stop, and it must still be reachable so the
    # tests above are proving the flag rather than an unrelated filter.
    root, files, test_files = two_slice_suite
    ids, _, _, total = ti.select_tests(
        ["apps/api/app/svc.py"],
        files,
        test_files,
        repo_root=root,
        scope=ti.SliceScope.of(paths=UNIT_B_PATHS),
    )
    assert ids == ["tests/unit/services/test_svc.py::test_a"]
    assert total == 10


def test_a_planned_slice_still_always_runs_its_contract_files(tmp_path: Path) -> None:
    # A planned slice lists files, so no listed path is the always-on directory itself.
    mine, theirs = "tests/contracts/test_a.py", "tests/contracts/test_b.py"
    for rel in (mine, theirs):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("")

    ids, _, _, _ = ti.select_tests(
        ["docs/x.md"],
        {"app/a.py": [f"{mine}::test_a"]},
        {mine: [f"{mine}::test_a"]},
        repo_root=tmp_path,
        scope=ti.SliceScope.of(paths=[mine], always=["tests/contracts"]),
    )

    assert ids == [mine]


@pytest.mark.parametrize(
    ("slice_ignore", "expected"),
    [
        ("", []),
        (
            "--ignore=tests/unit/services --ignore=tests/unit/agents",
            ["tests/unit/services", "tests/unit/agents"],
        ),
        # A bare path is accepted too, so the matrix may state either form.
        ("tests/unit/storage", ["tests/unit/storage"]),
    ],
)
def test_slice_ignore_is_parsed_into_paths(slice_ignore: str, expected: list[str]) -> None:
    assert ti._parse_ignore(slice_ignore) == expected


# ── the map is fetched from a trusted RUN, never a branch name ───────────────

REPO = "theexperiencecompany/gaia"


def _run(**overrides: Any) -> dict[str, Any]:
    run = {
        "id": 1,
        "created_at": "2026-08-30T00:00:00Z",
        "event": "push",
        "head_branch": "master",
        "head_repository": {"full_name": REPO},
    }
    run.update(overrides)
    return run


def _with_runs(api: FakeGitHub, runs: list[dict[str, Any]]) -> list[Request]:
    """Serve these runs as ci.yml's run listing; return every request the client made."""
    api.on("GET", r"/actions/workflows/ci\.yml/runs$", Reply(body={"workflow_runs": runs}))
    return api.requests


def _by_event(api: FakeGitHub, runs: list[dict[str, Any]]) -> list[Request]:
    """Serve each listing the runs of the event it asked for, as the API filters them."""

    def listing(req: Request) -> Reply:
        return Reply(body={"workflow_runs": [r for r in runs if r["event"] == req.query["event"]]})

    api.on("GET", r"/actions/workflows/ci\.yml/runs$", responder=listing)
    return api.requests


def test_the_run_query_asks_for_successful_master_pushes_and_merge_queue_runs(
    api: FakeGitHub,
) -> None:
    # The queue runs the full suite on the SHA master then fast-forwards to, so
    # its map is master's; a verified master push records none of its own.
    asked = _by_event(api, [_run(id=7)])
    assert ti._trusted_runs(REPO) == [(7, "2026-08-30T00:00:00Z")]
    push, queue = asked
    assert push.path == queue.path == f"/repos/{REPO}/actions/workflows/ci.yml/runs"
    assert {"event": "push", "status": "success"}.items() <= push.query.items()
    assert {"event": "merge_group", "status": "success"}.items() <= queue.query.items()


def test_a_gitea_mq_batch_run_records_a_trusted_map(api: FakeGitHub) -> None:
    # After the switch to gitea-mq the queue is a push run on a gitea-mq branch,
    # and verified master pushes record no maps: without this no map is ever fresh.
    _by_event(api, [_run(id=7, head_branch="gitea-mq/batch/3")])
    assert ti._trusted_runs(REPO) == [(7, "2026-08-30T00:00:00Z")]


def test_a_push_run_off_master_and_the_queue_is_rejected(api: FakeGitHub) -> None:
    _by_event(api, [_run(id=7, head_branch="feat/x")])
    assert ti._trusted_runs(REPO) == []


def test_a_merge_queue_map_newer_than_the_last_master_push_is_tried_first(
    api: FakeGitHub,
) -> None:
    _by_event(
        api,
        [
            _run(id=7, created_at="2026-08-28T00:00:00Z"),
            _run(id=9, created_at="2026-08-30T00:00:00Z", event="merge_group"),
            _run(id=8, created_at="2026-08-29T00:00:00Z", event="merge_group"),
        ],
    )
    assert ti._trusted_runs(REPO) == [
        (9, "2026-08-30T00:00:00Z"),
        (8, "2026-08-29T00:00:00Z"),
        (7, "2026-08-28T00:00:00Z"),
    ]


def test_a_merge_queue_run_from_a_fork_is_rejected(api: FakeGitHub) -> None:
    _by_event(api, [_run(id=7, event="merge_group", head_repository={"full_name": "x/gaia"})])
    assert ti._trusted_runs(REPO) == []


def test_a_pull_request_run_is_rejected(api: FakeGitHub) -> None:
    # The query says event=push; this re-checks the run itself, because a
    # query parameter is a filter, not a guarantee.
    _with_runs(api, [_run(id=7, event="pull_request")])
    assert ti._trusted_runs(REPO) == []


def test_a_run_from_a_fork_is_rejected(api: FakeGitHub) -> None:
    # The attack this closes: a fork branch NAMED master. The head repository,
    # not the branch string, is what says whose code produced the map.
    _with_runs(api, [_run(id=7, head_repository={"full_name": "attacker/gaia"})])
    assert ti._trusted_runs(REPO) == []


def test_the_newest_trusted_run_wins_over_an_untrusted_newer_one(api: FakeGitHub) -> None:
    # The API returns newest first; the fork's run is skipped, not taken.
    _with_runs(
        api,
        [
            _run(id=9, head_repository={"full_name": "attacker/gaia"}),
            _run(id=8, created_at="2026-08-29T00:00:00Z"),
        ],
    )
    assert ti._trusted_runs(REPO) == [(8, "2026-08-29T00:00:00Z")]


def _fetch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slice_name: str) -> int:
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("MAP_DIR", str(tmp_path / "maps"))
    monkeypatch.chdir(tmp_path)
    code: int = ti.main(["fetch", "--slice", slice_name])
    return code


def test_no_trusted_run_leaves_no_map(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _with_runs(api, [])
    assert _fetch(monkeypatch, tmp_path, "unit-a") == 0
    # No map, so `select` widens to ALL — never a narrower run.
    assert list((tmp_path / "maps").iterdir()) == []


def test_an_unreadable_run_listing_leaves_no_map_and_says_so(
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # An outage once read as "no trusted master run with a map yet": the
    # fallback is right (run everything), the reason it printed was not.
    api.on("GET", r".", Reply(503, {"message": "unavailable"}))

    assert _fetch(monkeypatch, tmp_path, "unit-a") == 0
    assert list((tmp_path / "maps").iterdir()) == []
    assert "trusted master runs are unreadable" in capsys.readouterr().out


def test_fetch_walks_trusted_runs_until_a_map_lands(
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing map on the newest run must fall through to the next-newest."""
    newest, older = 33135783419, 35056052489
    _with_runs(
        api,
        [
            _run(id=newest, created_at="2026-09-16T04:33:18Z"),
            _run(id=older, created_at="2026-08-28T00:00:00Z"),
        ],
    )
    tried: list[int] = []

    def fake_download(_repo: str, _artifact: str, run_id: int, _map_dir: Path) -> bool:
        tried.append(run_id)
        return run_id == older

    monkeypatch.setattr(ti, "_download_map", fake_download)

    assert _fetch(monkeypatch, tmp_path, "integration") == 0
    assert tried == [newest, older]
    assert f"map from run {older}" in capsys.readouterr().out


def test_a_pooled_slice_takes_every_map_of_its_pool_from_one_run(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Tests move between pool slices, so one slice's own map misses the ones that moved in."""
    _with_runs(api, [_run(id=9, created_at="2026-09-16T00:00:00Z"), _run(id=8)])

    def fake_download(_repo: str, artifact: str, run_id: int, map_dir: Path) -> bool:
        # Run 9 lost one of the three: its other two must not be mixed with run 8's.
        if run_id == 9 and artifact.endswith("contracts-c"):
            return False
        (map_dir / f"{artifact}.json").write_text(str(run_id))
        return True

    monkeypatch.setattr(ti, "_download_map", fake_download)

    assert _fetch(monkeypatch, tmp_path, "contracts-a") == 0
    assert {p.name: p.read_text() for p in (tmp_path / "maps").iterdir()} == {
        f"test-impact-map-contracts-{letter}.json": "8" for letter in "abc"
    }


def test_fetch_warns_only_when_every_trusted_run_lacks_a_map(
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    newest, older = 33135783419, 35056052489
    _with_runs(
        api,
        [
            _run(id=newest, created_at="2026-09-16T04:33:18Z"),
            _run(id=older, created_at="2026-08-28T00:00:00Z"),
        ],
    )
    monkeypatch.setattr(ti, "_download_map", lambda *_args: False)

    assert _fetch(monkeypatch, tmp_path, "integration") == 0
    out = capsys.readouterr().out
    assert (
        f"no test-impact-map-integration in any of the 2 newest trusted master runs (newest {newest})"
        in out
    )
    assert "running the whole slice" in out
    # The failed attempts must not leave a half-downloaded map behind: `select`
    # keys off the file's presence and a stale/empty blob would be trusted.
    assert not (tmp_path / "maps" / "test-impact-map-integration.json").exists()


def test_a_head_repository_of_null_is_rejected(api: FakeGitHub) -> None:
    # Deleted forks come back with head_repository: null, which must not match.
    _with_runs(api, [_run(id=7, head_repository=None)])
    assert ti._trusted_runs(REPO) == []


def _git_in(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_a_test_added_on_master_after_the_map_is_selected(tmp_path: Path) -> None:
    """The map at A knows nothing of the test master added at B, so diffing from B dropped it."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origin)], check=True)
    root = tmp_path / "repo"
    api = root / "apps" / "api"
    (api / "app").mkdir(parents=True)
    (api / "tests" / "unit").mkdir(parents=True)
    (api / "app" / "foo.py").write_text("x = 1\n")
    (api / "tests" / "unit" / "test_foo.py").write_text("def test_foo():\n    pass\n")
    _git_in(root, "init", "-q", "-b", "master")
    _git_in(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git_in(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "A")
    map_sha = _git_in(root, "rev-parse", "HEAD")
    (api / "tests" / "unit" / "test_new.py").write_text("def test_new():\n    pass\n")
    _git_in(root, "add", "-A")
    _git_in(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "B")
    _git_in(root, "remote", "add", "origin", str(origin))
    _git_in(root, "push", "-q", "origin", "master")
    _git_in(root, "checkout", "-qb", "pr")
    (api / "app" / "foo.py").write_text("x = 2\n")
    _git_in(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "C")

    impact_map = tmp_path / "map.json"
    impact_map.write_text(
        json.dumps(
            {
                "meta": {"sha": map_sha, "slice": "unit-a", "version": 1},
                "files": {"app/foo.py": ["tests/unit/test_foo.py::test_foo"]},
                # Unrelated tests, so one selected test stays under ALL_THRESHOLD.
                "test_files": {
                    "tests/unit/test_foo.py": ["tests/unit/test_foo.py::test_foo"],
                    **{
                        f"tests/unit/test_o{i}.py": [f"tests/unit/test_o{i}.py::t"]
                        for i in range(9)
                    },
                },
            }
        )
    )
    out = tmp_path / "selected.txt"
    result = subprocess.run(
        [
            sys.executable,
            str(CI / "test_impact.py"),
            "select",
            "--slice",
            "unit-a",
            "--map",
            str(impact_map),
            "--out",
            str(out),
            "--repo-root",
            str(api),
        ],
        cwd=root,
        env={**os.environ, "BASE_REF": "master", "SLICE_PATHS": "tests/unit"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "tests/unit/test_new.py" in out.read_text(), out.read_text()


def test_a_map_commit_outside_a_shallow_checkout_is_fetched_not_given_up_on(tmp_path: Path) -> None:
    """A depth-limited runner checkout lacked the map's commit, and selection quietly ran ALL."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origin)], check=True)
    # GitHub serves any reachable commit by its SHA; a local bare repo does only when asked.
    _git_in(origin, "config", "uploadpack.allowReachableSHA1InWant", "true")
    seed = tmp_path / "seed"
    api = seed / "apps" / "api"
    (api / "app").mkdir(parents=True)
    (api / "tests" / "unit").mkdir(parents=True)
    (api / "app" / "foo.py").write_text("x = 1\n")
    (api / "tests" / "unit" / "test_foo.py").write_text("def test_foo():\n    pass\n")
    ident = ["-c", "user.email=t@t", "-c", "user.name=t"]
    _git_in(seed, "init", "-q", "-b", "master")
    _git_in(seed, "add", "-A")
    _git_in(seed, *ident, "commit", "-qm", "A")
    map_sha = _git_in(seed, "rev-parse", "HEAD")
    (api / "tests" / "unit" / "test_new.py").write_text("def test_new():\n    pass\n")
    _git_in(seed, "add", "-A")
    _git_in(seed, *ident, "commit", "-qm", "B")
    _git_in(seed, "push", "-q", str(origin), "master")
    root = tmp_path / "repo"
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{origin}", str(root)], check=True)
    (root / "apps" / "api" / "app" / "foo.py").write_text("x = 2\n")
    _git_in(root, *ident, "commit", "-qam", "C")

    impact_map = tmp_path / "map.json"
    impact_map.write_text(
        json.dumps(
            {
                "meta": {"sha": map_sha, "slice": "unit-a", "version": 1},
                "files": {"app/foo.py": ["tests/unit/test_foo.py::test_foo"]},
                "test_files": {
                    "tests/unit/test_foo.py": ["tests/unit/test_foo.py::test_foo"],
                    **{
                        f"tests/unit/test_o{i}.py": [f"tests/unit/test_o{i}.py::t"]
                        for i in range(9)
                    },
                },
            }
        )
    )
    out = tmp_path / "selected.txt"
    result = subprocess.run(
        [
            sys.executable,
            str(CI / "test_impact.py"),
            "select",
            "--slice",
            "unit-a",
            "--map",
            str(impact_map),
            "--out",
            str(out),
            "--repo-root",
            str(root / "apps" / "api"),
        ],
        cwd=root,
        env={**os.environ, "SLICE_PATHS": "tests/unit"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    selected = out.read_text().split()
    assert "tests/unit/test_foo.py::test_foo" in selected, result.stdout
    assert "ALL" not in selected


def test_fetching_the_maps_commit_never_makes_a_full_checkout_shallow(tmp_path: Path) -> None:
    """A --depth=1 fetch writes .git/shallow, and the persistent box's later merge-base diffs fail."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", str(origin)], check=True)
    _git_in(origin, "config", "uploadpack.allowReachableSHA1InWant", "true")
    seed = tmp_path / "seed"
    api = seed / "apps" / "api"
    (api / "app").mkdir(parents=True)
    (api / "app" / "foo.py").write_text("x = 1\n")
    ident = ["-c", "user.email=t@t", "-c", "user.name=t"]
    _git_in(seed, "init", "-q", "-b", "master")
    _git_in(seed, "add", "-A")
    _git_in(seed, *ident, "commit", "-qm", "A")
    _git_in(seed, "push", "-q", str(origin), "master")
    root = tmp_path / "repo"
    subprocess.run(["git", "clone", "-q", f"file://{origin}", str(root)], check=True)
    # The map was recorded on a commit the checkout has never seen.
    _git_in(seed, "checkout", "-qb", "later")
    (api / "app" / "foo.py").write_text("x = 3\n")
    _git_in(seed, *ident, "commit", "-qam", "M")
    map_sha = _git_in(seed, "rev-parse", "HEAD")
    _git_in(seed, "push", "-q", str(origin), "later")

    impact_map = tmp_path / "map.json"
    impact_map.write_text(
        json.dumps(
            {
                "meta": {"sha": map_sha, "slice": "unit-a", "version": 1},
                "files": {"app/foo.py": ["tests/unit/test_foo.py::test_foo"]},
                "test_files": {"tests/unit/test_foo.py": ["tests/unit/test_foo.py::test_foo"]},
            }
        )
    )
    subprocess.run(
        [
            sys.executable, str(CI / "test_impact.py"), "select", "--slice", "unit-a",
            "--map", str(impact_map), "--out", str(tmp_path / "selected.txt"),
            "--repo-root", str(root / "apps" / "api"),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )  # fmt: skip

    assert _git_in(root, "cat-file", "-t", map_sha) == "commit"
    assert not (root / ".git" / "shallow").exists()


# ── retry-scope: the queue retries only what its diff cannot reach ──────────

# Enough other tests that one selected test stays under select's 30% ALL threshold.
OTHER_TESTS = [f"tests/integration/test_other.py::test_{i}" for i in range(8)]
FOO_MAP: dict[str, Any] = {
    "meta": {"sha": "unused", "slice": "integration", "version": 1},
    "files": {
        "app/foo.py": ["tests/integration/test_foo.py::test_foo"],
        "app/bar.py": ["tests/integration/test_bar.py::test_bar"],
        "app/other.py": OTHER_TESTS,
    },
    "test_files": {
        "tests/integration/test_foo.py": ["tests/integration/test_foo.py::test_foo"],
        "tests/integration/test_bar.py": ["tests/integration/test_bar.py::test_bar"],
        "tests/integration/test_other.py": OTHER_TESTS,
    },
}


def _retry_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    failed: list[str],
    changed: list[str],
    event: str = "merge_group",
    with_map: bool = True,
) -> tuple[list[str] | None, str]:
    """Run `retry-scope`; return the tests it hands back for a retry (None: no file) and its line."""
    api = tmp_path / "apps" / "api"
    for rel in FOO_MAP["test_files"]:
        (api / rel).parent.mkdir(parents=True, exist_ok=True)
        (api / rel).write_text("def test_x():\n    pass\n")
    (api / "app").mkdir(exist_ok=True)
    (api / "app" / "foo.py").write_text("")
    (api / "app" / "bar.py").write_text("")
    impact_map = tmp_path / "map.json"
    if with_map:
        impact_map.write_text(json.dumps(FOO_MAP))
    lastfailed = tmp_path / "lastfailed"
    lastfailed.write_text(json.dumps(dict.fromkeys(failed, True)))
    changed_file = tmp_path / "changed.txt"
    changed_file.write_text("".join(f"{c}\n" for c in changed))
    out = tmp_path / "retry.txt"
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    result = subprocess.run(
        [
            sys.executable, str(CI / "test_impact.py"), "retry-scope", "--slice", "integration",
            "--map", str(impact_map), "--changed", str(changed_file),
            "--lastfailed", str(lastfailed), "--out", str(out),
            "--repo-root", str(api), "--restrict-to", "tests/integration",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )  # fmt: skip
    retried = out.read_text().splitlines() if out.exists() else None
    return retried, result.stdout


def test_the_queue_retries_a_failure_its_diff_cannot_reach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run 47614811333: a group that never touched the vector catch-up was ejected by its test."""
    retried, line = _retry_scope(
        tmp_path,
        monkeypatch,
        failed=["tests/integration/test_bar.py::test_bar"],
        changed=["apps/api/app/foo.py"],
    )
    assert retried == ["tests/integration/test_bar.py::test_bar"], line
    assert "retrying 1 test(s) once" in line


def test_a_failure_the_diff_reaches_is_never_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retried, line = _retry_scope(
        tmp_path,
        monkeypatch,
        failed=[
            "tests/integration/test_bar.py::test_bar",
            "tests/integration/test_foo.py::test_foo",
        ],
        changed=["apps/api/app/foo.py"],
    )
    assert retried is None
    assert "the diff reaches 1 failed test(s): tests/integration/test_foo.py::test_foo" in line


def test_a_changed_test_file_is_reached_by_its_own_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retried, _ = _retry_scope(
        tmp_path,
        monkeypatch,
        failed=["tests/integration/test_bar.py::test_bar[case-1]"],
        changed=["apps/api/tests/integration/test_bar.py"],
    )
    assert retried is None


@pytest.mark.parametrize(
    "changed",
    [
        ["apps/api/tests/conftest.py"],
        ["scripts/ci/pytest.sh"],
        ["apps/api/app/new.py"],
    ],
)
def test_a_diff_that_reaches_the_whole_slice_retries_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: list[str]
) -> None:
    (tmp_path / "apps" / "api" / "app").mkdir(parents=True)
    (tmp_path / "apps" / "api" / "app" / "new.py").write_text("")
    retried, line = _retry_scope(
        tmp_path, monkeypatch, failed=["tests/integration/test_bar.py::test_bar"], changed=changed
    )
    assert retried is None
    assert "the diff reaches this whole slice" in line


@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_only_a_merge_queue_run_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    """A PR push has a human to stabilise the flake; a retry there would hide it from them."""
    retried, line = _retry_scope(
        tmp_path,
        monkeypatch,
        failed=["tests/integration/test_bar.py::test_bar"],
        changed=["apps/api/app/foo.py"],
        event=event,
    )
    assert retried is None
    assert "only a merge_group run retries" in line


def test_without_a_map_the_reach_is_unknown_and_nothing_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The browser and bridge slices fetch no map: their app runs where coverage cannot see."""
    retried, line = _retry_scope(
        tmp_path,
        monkeypatch,
        failed=["tests/integration/test_bar.py::test_bar"],
        changed=["apps/api/app/foo.py"],
        with_map=False,
    )
    assert retried is None
    assert "no test-impact map landed" in line


def test_a_collection_error_is_never_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    retried, line = _retry_scope(
        tmp_path,
        monkeypatch,
        failed=["tests/integration/test_bar.py"],
        changed=["apps/api/app/foo.py"],
    )
    assert retried is None
    assert "failed to collect" in line


def test_a_red_run_with_no_failed_test_recorded_is_never_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash, a timeout or a coverage miss names no test, so nothing is safe to retry."""
    retried, line = _retry_scope(tmp_path, monkeypatch, failed=[], changed=["apps/api/app/foo.py"])
    assert retried is None
    assert "no failed test recorded" in line


def test_more_failures_than_a_retry_covers_are_never_retried() -> None:
    failed = [f"tests/integration/test_bar.py::test_{i}" for i in range(ti.RETRY_MAX_TESTS + 1)]
    tests, why = ti.retry_decision(failed, [], "")
    assert tests == []
    assert f"over the {ti.RETRY_MAX_TESTS}" in why
    assert ti.retry_decision(failed[:-1], [], "")[0] == failed[:-1]


def test_maps_land_per_job_on_a_runner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The record step leaves each run's own map in the box's checkout; only a fetched one is read."""
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    assert ti.map_dir() == tmp_path / "test-impact-map"
    monkeypatch.delenv("RUNNER_TEMP")
    assert ti.map_dir() == Path(ti.DEFAULT_MAP_DIR)


def test_fetch_never_leaves_an_earlier_jobs_map_to_be_read(
    api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stale = tmp_path / "maps" / "test-impact-map-unit-a.json"
    stale.parent.mkdir()
    stale.write_text(json.dumps(FOO_MAP))
    _with_runs(api, [_run(id=8)])
    monkeypatch.setattr(ti, "_download_map", lambda *_args: False)

    assert _fetch(monkeypatch, tmp_path, "unit-a") == 0
    assert not stale.exists()
