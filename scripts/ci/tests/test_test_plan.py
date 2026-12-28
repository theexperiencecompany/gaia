"""pytest.sh slices: each run packs the pooled slices' test files by measured time.

Driven as the real script in a sandboxed tree, against a fake GitHub for the run
listing and a fake gh for the timing artifacts. A file the plan drops is a test
that silently stops running, so that is the first thing pinned here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from github_fake import REPO, FakeGitHub, Reply, serve
import pytest

CI = Path(__file__).resolve().parents[1]
UNIT_FILES = [f"tests/unit/{name}/test_{name}.py" for name in "abcdef"]


def _slice(name: str, paths: str, **overrides: str) -> dict[str, Any]:
    needs = dict.fromkeys(
        ("services", "chromium", "models", "serial", "contexts", "engines"), "false"
    )
    return {"name": name, "paths": paths, "ignore": "", "packages": "", **needs, **overrides}


SLICES = [
    _slice("unit-a", "tests/unit", pool="unit"),
    _slice("unit-b", "tests/unit", pool="unit"),
    _slice("bridge", "tests/real/test_bridge.py", services="true"),
]


@dataclass
class Sandbox:
    root: Path
    api: FakeGitHub
    # run id -> {artifact name: {test file: seconds}}, as `gh run download` would land them.
    artifacts: Path

    def record(self, run_id: int, **slices: Mapping[str, float]) -> None:
        for name, seconds in slices.items():
            target = self.artifacts / str(run_id) / f"test-timings-{name}"
            target.mkdir(parents=True)
            (target / f"test-timings-{name}.json").write_text(json.dumps(seconds))

    def runs(self, *ids: int, **fields: Any) -> None:
        runs = [
            {
                "id": run_id,
                "created_at": f"2026-12-{20 - index:02}T00:00:00Z",
                "event": "push",
                "head_branch": "gitea-mq/batch/1",
                "head_repository": {"full_name": REPO},
                **fields,
            }
            for index, run_id in enumerate(ids)
        ]
        self.api.on("GET", r"/ci\.yml/runs$", Reply(body={"workflow_runs": runs}))

    def run(self, command: str, **env: str) -> subprocess.CompletedProcess[str]:
        timings = self.root / "downloads"
        base = self.api.env(TEST_TIMINGS_DIR=str(timings), ARTIFACTS=str(self.artifacts))
        base["PATH"] = f"{self.root / 'bin'}:{base['PATH']}"
        return subprocess.run(
            ["bash", str(self.root / "scripts" / "ci" / "pytest.sh"), command],
            env={**base, **env},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def publish(self) -> subprocess.CompletedProcess[str]:
        """Fetch the timings and plan, as detect's two steps do."""
        shutil.rmtree(self.root / "downloads", ignore_errors=True)
        assert self.run("timings").returncode == 0
        return self.run("slices")

    def planned(self, result: subprocess.CompletedProcess[str]) -> dict[str, list[str]]:
        assert result.returncode == 0, result.stderr
        outputs = dict(line.split("=", 1) for line in result.stdout.splitlines())
        return {n: d["paths"].split() for n, d in json.loads(outputs["slice_defs"]).items()}


@pytest.fixture
def sandbox(tmp_path: Path) -> Iterator[Sandbox]:
    scripts = tmp_path / "scripts" / "ci"
    (scripts / "lib").mkdir(parents=True)
    for name in (
        "pytest.sh",
        "lib/log.sh",
        "lib/test_slices.py",
        "lib/only_checks.py",
        "lib/github.py",
    ):
        shutil.copy(CI / name, scripts / name)
    (scripts / "lib" / "test-slices.json").write_text(json.dumps({"slices": SLICES}))
    for file in (*UNIT_FILES, "tests/unit/a/conftest.py", "tests/real/test_bridge.py"):
        path = tmp_path / "apps" / "api" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    # gh run download <id> --repo R -p 'test-timings-*' -D <dir>
    gh.write_text('#!/usr/bin/env bash\nmkdir -p "$9" && cp -R "$ARTIFACTS/$3/." "$9"\n')
    gh.chmod(0o755)
    with serve() as api:
        box = Sandbox(tmp_path, api, tmp_path / "artifacts")
        box.runs()
        yield box


def test_the_longest_file_is_packed_first_onto_the_lightest_slice(sandbox: Sandbox) -> None:
    a, b, c, d, e, f = UNIT_FILES
    sandbox.runs(7)
    sandbox.record(7, **{"unit-a": {a: 10, b: 0.5, c: 0.5}, "unit-b": {d: 4, e: 3, f: 1}})

    planned = sandbox.planned(sandbox.publish())

    assert planned["unit-a"] == [a]
    assert planned["unit-b"] == [b, c, d, e, f]
    assert planned["bridge"] == ["tests/real/test_bridge.py"]


def test_a_file_with_no_timing_weighs_the_median_file(sandbox: Sandbox) -> None:
    a, b, c, d, e, f = UNIT_FILES
    sandbox.runs(7)
    # f is new: at the median (3) it lands beside b and c, at zero it would not move them.
    sandbox.record(7, **{"unit-a": {a: 9, b: 3, c: 3}, "unit-b": {d: 3, e: 3}})

    planned = sandbox.planned(sandbox.publish())

    assert planned == {**planned, "unit-a": [a, e], "unit-b": [b, c, d, f]}


def test_the_newest_run_that_recorded_timings_is_the_one_read(sandbox: Sandbox) -> None:
    a, *rest = UNIT_FILES
    # 9 is a batch that ran no tests, 8 has the newest timings, 7 is stale.
    sandbox.runs(9, 8, 7)
    sandbox.record(8, **{"unit-a": {a: 50, **dict.fromkeys(rest, 1)}})
    sandbox.record(7, **{"unit-a": {a: 1}})

    result = sandbox.publish()

    assert sandbox.planned(result)["unit-a"] == [a]
    assert "timings from run 8" in result.stderr


@pytest.mark.parametrize(
    "fields", [{"head_branch": "master"}, {"head_repository": {"full_name": "x/gaia"}}]
)
def test_only_this_repos_queue_batches_are_read(sandbox: Sandbox, fields: dict[str, Any]) -> None:
    sandbox.runs(7, **fields)
    sandbox.record(7, **{"unit-a": {UNIT_FILES[0]: 50}})

    result = sandbox.publish()

    sandbox.planned(result)
    assert "no test timings readable" in result.stderr


def test_only_a_few_runs_are_downloaded_and_the_plan_itself_asks_for_nothing(
    sandbox: Sandbox,
) -> None:
    sandbox.runs(9, 8, 7, 6, 5)
    sandbox.record(5, **{"unit-a": {UNIT_FILES[0]: 50}})

    assert "searched 4 batch run(s)" in sandbox.run("timings").stdout
    asked = len(sandbox.api.requests)
    result = sandbox.run("slices")

    sandbox.planned(result)
    assert len(sandbox.api.requests) == asked
    assert "no test timings readable" in result.stderr


@pytest.mark.parametrize("outage", [False, True])
def test_without_timings_the_split_is_the_same_every_time_and_warns(
    sandbox: Sandbox, outage: bool
) -> None:
    if outage:
        sandbox.api.on("GET", r".", Reply(503, {"message": "unavailable"}))

    first, second = sandbox.publish(), sandbox.publish()

    assert first.stdout == second.stdout
    planned = sandbox.planned(first)
    assert [len(planned["unit-a"]), len(planned["unit-b"])] == [3, 3]
    assert Counter(planned["unit-a"] + planned["unit-b"]) == Counter(UNIT_FILES)
    assert "::warning::test plan: no test timings readable" in first.stderr


def test_a_tier_that_runs_no_tests_does_not_warn_of_missing_timings(sandbox: Sandbox) -> None:
    result = sandbox.run("slices", CI_TIER="fast")

    sandbox.planned(result)
    assert "::warning::" not in result.stderr


@pytest.mark.parametrize(
    ("broken", "report"),
    [
        ("[sorted(group) for group in groups][:-1]", "dropped: tests/unit/"),
        ("[sorted(group) for group in groups] + [files[:1]]", f"listed twice: {UNIT_FILES[0]}"),
    ],
)
def test_a_packing_that_loses_or_repeats_a_file_fails_the_run(
    sandbox: Sandbox, broken: str, report: str
) -> None:
    module = sandbox.root / "scripts" / "ci" / "lib" / "test_slices.py"
    source = module.read_text()
    packed = "return [sorted(group) for group in groups]"
    assert packed in source
    module.write_text(source.replace(packed, f"return {broken}"))

    result = sandbox.publish()

    assert result.returncode != 0
    assert report in result.stderr
    assert "slice_defs=" not in result.stdout


def test_a_pool_whose_slices_need_different_things_fails_the_run(sandbox: Sandbox) -> None:
    slices = [SLICES[0], {**SLICES[1], "services": "true"}]
    (sandbox.root / "scripts" / "ci" / "lib" / "test-slices.json").write_text(
        json.dumps({"slices": slices})
    )

    result = sandbox.publish()

    assert result.returncode != 0
    assert "pool unit: its slices differ in 'services'" in result.stderr


def test_a_slices_verdict_records_the_seconds_each_test_file_took(tmp_path: Path) -> None:
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_x.py").write_text("")
    junit = tmp_path / "junit.xml"
    junit.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.unit.test_x" name="test_a[1.5::b]" time="1.5"/>'
        '<testcase classname="tests.unit.test_x.TestY" name="test_b" time="2.25"/>'
        "</testsuite></testsuites>"
    )

    subprocess.run(
        [sys.executable, str(CI / "verdict.py"), "pytest-verdict", str(junit)]
        + ["--lane", "test-python/unit-a", "--exit-code", "0", "--out", str(tmp_path / "v")]
        + ["--timings", str(tmp_path / "timings.json")],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    assert json.loads((tmp_path / "timings.json").read_text()) == {"tests/unit/test_x.py": 3.75}


def _python_slices(result: subprocess.CompletedProcess[str]) -> list[str]:
    assert result.returncode == 0, result.stderr
    outputs = dict(line.split("=", 1) for line in result.stdout.splitlines())
    names: list[str] = json.loads(outputs["python_slices"])
    return names


def test_a_run_limited_to_one_slice_runs_the_whole_pool_that_may_hold_its_tests(
    sandbox: Sandbox,
) -> None:
    pooled = sandbox.run("slices", ONLY_CHECKS='["test-python (unit-b)"]')
    alone = sandbox.run("slices", ONLY_CHECKS='["lint-python", "test-python (bridge)"]')

    assert _python_slices(pooled) == ["unit-a", "unit-b"]
    assert _python_slices(alone) == ["bridge"]


def test_a_run_limited_to_other_checks_keeps_every_slice_planned(sandbox: Sandbox) -> None:
    result = sandbox.run("slices", ONLY_CHECKS='["web-build / cf-build"]')

    assert _python_slices(result) == ["unit-a", "unit-b", "bridge"]


def test_a_slice_that_does_not_exist_fails_the_run(sandbox: Sandbox) -> None:
    """Planning nothing for it would read as a pass."""
    result = sandbox.run("slices", ONLY_CHECKS='["test-python (gone)"]')

    assert result.returncode != 0
    assert "no slice of the gate is named gone" in result.stderr


def test_pytest_verdict_fails_on_new_slow_test_and_honours_ratcheted_baseline(
    tmp_path: Path,
) -> None:
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_x.py").write_text("")
    baseline = tmp_path / "slow-tests.txt"
    baseline.write_text("# legacy\ntests.unit.test_x::test_legacy_slow\n")
    junit = tmp_path / "junit.xml"
    junit.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.unit.test_x" name="test_fast" time="0.2"/>'
        '<testcase classname="tests.unit.test_x" name="test_legacy_slow" time="10.5"/>'
        '<testcase classname="tests.unit.test_x" name="test_new_slow" time="9.4"/>'
        "</testsuite></testsuites>"
    )

    fail = subprocess.run(
        [sys.executable, str(CI / "verdict.py"), "pytest-verdict", str(junit)]
        + ["--lane", "test-python/unit-a", "--exit-code", "0", "--out", str(tmp_path / "v1")]
        + ["--max-test-seconds", "8", "--slow-baseline", str(baseline)],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert fail.returncode == 1
    verdict = json.loads((tmp_path / "v1" / "test-python" / "unit-a.json").read_text())
    assert verdict["status"] == "fail"
    assert [f["file"] for f in verdict["findings"]] == ["tests/unit/test_x.py"]
    assert [f["message"] for f in verdict["findings"]] == [
        "SLOW tests.unit.test_x::test_new_slow (9.4s > 8s budget)"
    ]

    # Once the new slow test is sped up (only legacy remains), the slice passes.
    junit.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.unit.test_x" name="test_fast" time="0.2"/>'
        '<testcase classname="tests.unit.test_x" name="test_legacy_slow" time="10.5"/>'
        "</testsuite></testsuites>"
    )
    ok = subprocess.run(
        [sys.executable, str(CI / "verdict.py"), "pytest-verdict", str(junit)]
        + ["--lane", "test-python/unit-a", "--exit-code", "0", "--out", str(tmp_path / "v2")]
        + ["--max-test-seconds", "8", "--slow-baseline", str(baseline)],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0, ok.stderr
