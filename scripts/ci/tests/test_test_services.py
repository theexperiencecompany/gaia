"""test-services.sh: lanes, reconciliation and namespace hygiene.

``docker`` is stubbed with a recorder, so these exercise the real
script — its fingerprinting, its flock-guarded reconcile loop and its SQL —
without a Docker daemon. Each test names a defect that shipped:

* teardown ran from ``if: always()`` on lanes that never started services and
  hard-failed, reddening green lanes;
* ``up`` never reconciled a running container against changed flags;
* a developer machine's ``up`` reuses the containers a previous run left, yet
  ``prepare`` trusted the namespace it inherited to be clean;
* the four service image digests lived in three files at once.
"""

from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time

import pytest

CI = Path(__file__).parent.parent
SCRIPT = CI / "test-services.sh"

DOCKER_STUB = """\
#!/usr/bin/env bash
# A small fake, not just a recorder: `run` remembers the config label it was
# given per container and `inspect` hands it back, so the script's reconcile
# loop is exercised for real. $REC/running flips liveness for every container.
printf '%s\\n' "$*" >> "$REC/docker.log"
case "$1" in
  inspect)
    name="${!#}"
    case "$*" in
      *State.Running*) cat "$REC/running" 2>/dev/null || echo true ;;
      *gaia.ci.config*) cat "$REC/label-$name" 2>/dev/null || true ;;
      *gaia.postgres.hash*) cat "$REC/pghash-${name//[^a-zA-Z0-9._-]/_}" 2>/dev/null || true ;;
    esac
    exit 0 ;;
  run)
    name=""; label=""
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --name) name="$2"; shift ;;
        --label) label="${2#gaia.ci.config=}"; shift ;;
      esac
      shift
    done
    [[ -n "$name" ]] && printf '%s\\n' "$label" > "$REC/label-$name"
    echo "container-id"; exit 0 ;;
  # $REC/daemon-down: no Docker daemon answers.
  info) [ ! -f "$REC/daemon-down" ]; exit ;;
  pull|logs) exit 0 ;;
  rm)
    for a in "$@"; do rm -f "$REC/label-$a"; done
    exit 0 ;;
  exec)
    # $REC/rabbit-hangs holds how many more rabbitmqctl calls hang, as a wedged broker's do.
    case "$*" in *rabbitmqctl*)
      left="$(cat "$REC/rabbit-hangs" 2>/dev/null || echo 0)"
      if [ "$left" -gt 0 ]; then
        echo $((left - 1)) > "$REC/rabbit-hangs"
        exec sleep 30
      fi ;;
    esac
    # $REC/rabbit-store-broken: the broker answers diagnostics but cannot write its metadata store.
    if [ -f "$REC/rabbit-store-broken" ]; then
      case "$*" in *rabbitmqctl*rabbit_vhost:add*) echo "Error: metadata store unavailable" >&2; exit 69 ;; esac
    fi
    # $REC/pg-setup-probes: for that many more probes only the setup server is up, on the socket alone.
    case "$*" in *pg_isready*)
      left="$(cat "$REC/pg-setup-probes" 2>/dev/null || echo 0)"
      if [ "$left" -gt 0 ]; then
        echo $((left - 1)) > "$REC/pg-setup-probes"
        case "$*" in *"-h 127.0.0.1"*) exit 2 ;; *) exit 0 ;; esac
      fi ;;
    esac
    # $REC/hang-<command> makes that command never answer, like a wedged broker.
    for a in "$@"; do [ -f "$REC/hang-$a" ] && exec sleep 600; done
    # psql SELECT-1 existence probe answers "1"; everything else just succeeds.
    case "$*" in *"SELECT 1 FROM pg_database"*) echo 1 ;; esac
    # The per-worker databases the suite left beside the lane's own.
    case "$*" in *"SELECT datname FROM pg_database"*)
      printf '%s\n' gaia_test_r4_pgrepo_abcd1234_gw0 gaia_test_r4_browser_abcd1234_gw1
      [ -f "$REC/include-schema-db" ] && printf '%s\n' gaia_test_schema
      ;; esac
    # $REC/redis-down stands in for that server erroring.
    [ -f "$REC/redis-down" ] && case "$*" in *redis-cli*) exit 1 ;; esac
    exit 0 ;;
esac
exit 0
"""


def make_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    p = bin_dir / "docker"
    p.write_text(DOCKER_STUB)
    p.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": os.environ.get("HOME", "/tmp"),
        "REC": str(tmp_path),
        "GAIA_CI_RUNDIR": str(tmp_path),
        "RUNNER_INDEX": "3",
    }
    env.update(extra)
    return env


def run(tmp_path: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=make_env(tmp_path, **extra),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=CI.parent.parent,
    )


def env_file(tmp_path: Path, lane: int, uid: int | None = None) -> Path:
    """Return lane's env file as the user uid sees it; the caller's own without one."""
    return tmp_path / f"gaia-test-services-{lane}-{os.getuid() if uid is None else uid}.env"


def docker_log(tmp_path: Path) -> str:
    log = tmp_path / "docker.log"
    return log.read_text() if log.exists() else ""


# --- two users of one machine --------------------------------------------------


def test_another_users_files_in_the_shared_run_dir_do_not_stop_a_lane(tmp_path: Path) -> None:
    """The second account on the M4 got Permission denied on the first one's files."""
    theirs = [tmp_path / "gaia-test-services-3.env", tmp_path / "gaia-test-services.lock"]
    for path in theirs:
        path.write_text("another user's\n")
        path.chmod(0o444)

    up = run(tmp_path, "up")
    prepared = run(tmp_path, "prepare")

    assert up.returncode == 0, up.stderr
    assert prepared.returncode == 0, prepared.stderr
    assert "localhost:5732/gaia_test" in env_file(tmp_path, 3).read_text()


# --- teardown must never red a green lane -----------------------------------


def test_up_without_a_docker_daemon_fails_at_once_and_says_so(tmp_path: Path) -> None:
    """Regression: each pull and build was retried five times against a dead daemon, 11 minutes in all."""
    (tmp_path / "daemon-down").touch()
    result = run(tmp_path, "up")

    assert result.returncode != 0
    assert "Docker daemon does not answer" in result.stdout + result.stderr
    assert "pull" not in docker_log(tmp_path)


def test_down_without_services_succeeds(tmp_path: Path) -> None:
    # unit-a / unit-b run with services: "false" and never call `up`, yet their
    # `if: always()` teardown still calls down.
    (tmp_path / "running").write_text("false\n")
    proc = run(tmp_path, "down")
    assert proc.returncode == 0


def test_down_removes_this_jobs_containers(tmp_path: Path) -> None:
    proc = run(tmp_path, "down")
    assert proc.returncode == 0
    assert "gaia-test-postgres-3" in docker_log(tmp_path)


# --- each lane binds its own ports -------------------------------------------


def test_a_lane_binds_the_canonical_ports_offset_by_its_index(tmp_path: Path) -> None:
    proc = run(tmp_path, "up")
    assert "lane 3" in proc.stdout
    assert "5732" in proc.stdout  # 5432 + RUNNER_INDEX(3) * 100


@pytest.mark.parametrize("index", ["13", "16", "lane-2"])
def test_up_refuses_a_runner_index_outside_the_lanes_before_starting_anything(
    tmp_path: Path, index: str
) -> None:
    # `up` started lane 16's containers, then `exec` refused the lane.
    proc = run(tmp_path, "up", RUNNER_INDEX=index)
    assert proc.returncode != 0
    assert "RUNNER_INDEX must be a lane from 0 to 12" in proc.stderr
    assert not [line for line in docker_log(tmp_path).splitlines() if line.startswith("run ")]


def test_per_job_up_starts_every_container_without_a_restart_policy(tmp_path: Path) -> None:
    # macOS bash 3.2 treats an empty "${arr[@]}" as unbound under set -u, so a
    # local per-job `up` died after starting Postgres alone.
    proc = run(tmp_path, "up")
    assert proc.returncode == 0, proc.stderr
    runs = [line for line in docker_log(tmp_path).splitlines() if line.startswith("run ")]
    assert len(runs) == 3
    assert not any("--restart" in line for line in runs)


# --- up reconciles a running container against changed flags ----------------


def test_the_write_log_of_postgres_takes_a_small_part_of_its_disk(tmp_path: Path) -> None:
    assert run(tmp_path, "up").returncode == 0

    (started,) = [line for line in docker_log(tmp_path).splitlines() if "max_connections=" in line]
    (disk_gb,) = re.findall(r"tmpfs \S*size=(\d+)g", started)
    (log_mb,) = re.findall(r"max_wal_size=(\d+)MB", started)
    assert int(log_mb) * 4 <= int(disk_gb) * 1024


def test_up_is_a_noop_when_the_config_fingerprint_matches(tmp_path: Path) -> None:
    first = run(tmp_path, "up")
    assert first.returncode == 0
    (tmp_path / "docker.log").unlink()
    second = run(tmp_path, "up")
    assert "already healthy" in second.stdout
    assert "\nrun " not in "\n" + docker_log(tmp_path)


def test_up_recreates_a_container_started_with_stale_flags(tmp_path: Path) -> None:
    # A Postgres still running with the old max_connections must be replaced,
    # not left serving a suite sized for the new one.
    run(tmp_path, "up")
    (tmp_path / "label-gaia-test-postgres-3").write_text("stale-fingerprint\n")
    (tmp_path / "docker.log").unlink()
    proc = run(tmp_path, "up")
    assert proc.returncode == 0
    assert "gaia-test-postgres-3: running with stale configuration" in proc.stderr
    log = docker_log(tmp_path)
    assert "rm -f gaia-test-postgres-3" in log
    assert "max_connections=300" in log
    # Only the drifted container is touched; the others keep serving.
    assert "rm -f gaia-test-redis-3" not in log


# --- prepare cleans the namespace instead of trusting it --------------------


def _worker_databases_dropped(log: str, names: list[str]) -> list[str]:
    """Return the names the logged worker-database LIKE pattern selects for dropping."""
    found = re.search(r"WHERE datname LIKE '(.+?)'", log)
    assert found is not None
    pattern = re.escape(found.group(1)).replace(r"\\_", "\x00").replace("%", ".*")
    regex = re.compile(pattern.replace("_", ".").replace("\x00", "_"))
    return [name for name in names if regex.fullmatch(name)]


def _provisioned_vhosts(tmp_path: Path) -> dict[str, str]:
    # The definitions are the import's last argument, after the `sh -c` script's "_" $0.
    [imported] = _rabbit_calls(tmp_path, "import_definitions")
    definitions = json.loads(imported.split(" _ ", 1)[1])
    granted = {grant["vhost"]: grant["user"] for grant in definitions["permissions"]}
    assert [vhost["name"] for vhost in definitions["vhosts"]] == list(granted)
    return granted


def test_perjob_prepare_gives_each_worker_its_own_vhost_beside_the_default(
    tmp_path: Path,
) -> None:
    # Two browser stacks on one vhost took each other's bot deliveries, so the slice ran serial.
    proc = run(tmp_path, "prepare")
    assert proc.returncode == 0, proc.stderr
    workers = [f"gaia_test_gw{n}" for n in range(16)]
    assert _provisioned_vhosts(tmp_path) == dict.fromkeys(["/", *workers], "guest")
    written = env_file(tmp_path, 3).read_text()
    assert "GAIA_RABBITMQ_VHOST_BASE=gaia_test" in written
    assert "GAIA_RABBITMQ_WORKER_VHOSTS=16" in written


@pytest.mark.parametrize(
    ("marker", "service"),
    [("redis-down", "Redis")],
)
def test_prepare_fails_when_a_store_cannot_be_cleaned(
    tmp_path: Path, marker: str, service: str
) -> None:
    (tmp_path / marker).touch()
    env_file = tmp_path / "env"
    proc = run(tmp_path, "prepare", GITHUB_ENV=str(env_file))
    assert proc.returncode != 0
    assert service in proc.stderr
    assert "docker restart" in proc.stderr
    assert not env_file.exists()


def test_perjob_prepare_publishes_endpoints_without_the_bookkeeping_list(
    tmp_path: Path,
) -> None:
    gh_env = tmp_path / "github.env"
    gh_env.touch()
    proc = run(tmp_path, "prepare", GITHUB_ENV=str(gh_env))
    assert proc.returncode == 0
    written = env_file(tmp_path, 3).read_text()
    assert "GAIA_TEST_CONTAINERS=" in written
    assert "GAIA_TEST_CONTAINERS=" not in gh_env.read_text()
    assert "DATABASE_URL=postgresql://gaia:gaia@localhost:5732/gaia_test" in gh_env.read_text()


def test_perjob_prepare_cleans_containers_an_earlier_run_left_behind(tmp_path: Path) -> None:
    # A developer machine's `up` reuses healthy per-job containers, so one local
    # run's booked spend tripped the budget wall in the next (#2114).
    proc = run(tmp_path, "prepare")
    assert proc.returncode == 0, proc.stderr
    log = docker_log(tmp_path)
    assert "DROP DATABASE IF EXISTS gaia_test WITH (FORCE)" in log
    assert "CREATE DATABASE gaia_test OWNER gaia" in log
    assert "seq 0 31" in log  # every Redis DB the per-job server has
    deleted = re.search(r"grep -xE '(.+?)'", log)
    assert deleted is not None and re.fullmatch(deleted.group(1), "/")
    assert "/" in _provisioned_vhosts(tmp_path)
    names = ["gaia_test_pgrepo_gw0", "gaia_test_browser_gw1", "gaia_testing", "postgres"]
    assert _worker_databases_dropped(log, names) == [
        "gaia_test_pgrepo_gw0",
        "gaia_test_browser_gw1",
    ]


def test_a_developer_machine_defaults_to_a_lane_clear_of_the_dev_stacks_ports(
    tmp_path: Path,
) -> None:
    # Lane 0 is the canonical 5432/6379 a running `mise dev` already holds.
    env = make_env(tmp_path)
    del env["RUNNER_INDEX"]
    env.pop("GITHUB_ACTIONS", None)
    proc = subprocess.run(
        ["bash", str(SCRIPT), "prepare"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=CI.parent.parent,
    )
    assert proc.returncode == 0, proc.stderr
    written = env_file(tmp_path, 12).read_text()
    assert "DATABASE_URL=postgresql://gaia:gaia@localhost:6632/gaia_test" in written


def test_a_github_runner_without_an_index_keeps_lane_zero(tmp_path: Path) -> None:
    env = make_env(tmp_path, GITHUB_ACTIONS="true")
    del env["RUNNER_INDEX"]
    proc = subprocess.run(
        ["bash", str(SCRIPT), "prepare"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=CI.parent.parent,
    )
    assert proc.returncode == 0, proc.stderr
    assert "localhost:5432/gaia_test" in env_file(tmp_path, 0).read_text()


def test_exec_runs_the_command_against_this_lanes_services(tmp_path: Path) -> None:
    # Overrides what the caller exported: a worktree's mise env points REDIS_URL at the dev stack.
    proc = run(
        tmp_path,
        "exec",
        "--",
        "bash",
        "-c",
        'echo "$REDIS_URL $POSTGRES_URL $USE_REAL_SERVICES"',
        REDIS_URL="redis://localhost:7003/0",
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == (
        "redis://localhost:6679/0 postgresql://gaia:gaia@localhost:5732/gaia_test 1"
    )
    assert "run -d" in docker_log(tmp_path)


def test_the_command_does_not_keep_every_other_lane_from_starting(tmp_path: Path) -> None:
    """A 40-minute browser run held the lock of `up`, and each new lane gave up after 10."""
    make_env(tmp_path)
    flock = tmp_path / "bin" / "flock"  # macOS has none, and `up` skips the lock without it
    flock.write_text("#!/usr/bin/env bash\nexit 0\n")
    flock.chmod(0o755)
    holds_it = "if { true >&9; } 2>/dev/null; then echo held; else echo free; fi"

    proc = run(tmp_path, "exec", "--", "bash", "-c", holds_it)

    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "gaia-test-services.lock").exists()
    assert proc.stdout.splitlines()[-1] == "free"


def test_exec_passes_the_commands_exit_status_through(tmp_path: Path) -> None:
    assert run(tmp_path, "exec", "--", "bash", "-c", "exit 7").returncode == 7


def _popen_exec(tmp_path: Path, command: str, name: str) -> subprocess.Popen[bytes]:
    """Start a background exec whose output lands in <name>.out / <name>.err under tmp_path."""
    # Files, not pipes: nobody drains a pipe while the test waits, and a loaded macOS shrinks
    # pipe buffers to 512 bytes, so the run blocks on its own log lines. A parent shell reaps
    # the run the moment it ends, as mise does; a zombie still answers kill -0.
    with (tmp_path / f"{name}.out").open("w") as out, (tmp_path / f"{name}.err").open("w") as err:
        return subprocess.Popen(
            ["bash", "-c", 'bash "$0" exec -- bash -c "$1"; exit $?', str(SCRIPT), command],
            env=make_env(tmp_path),
            stdout=out,
            stderr=err,
            cwd=CI.parent.parent,
            start_new_session=True,
        )


def _stop(procs: list[subprocess.Popen[bytes]]) -> None:
    for proc in procs:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def test_a_second_exec_on_one_lane_waits_instead_of_wiping_the_first(tmp_path: Path) -> None:
    release = tmp_path / "release"
    started = tmp_path / "started"
    first = _popen_exec(
        tmp_path, f"touch {started}; while [ ! -f {release} ]; do sleep 0.1; done", "first"
    )
    procs = [first]
    try:
        for _ in range(100):
            if started.exists():
                break
            time.sleep(0.1)
        assert started.exists(), "first run never reached its command"
        drops_before = docker_log(tmp_path).count("DROP DATABASE")
        second = _popen_exec(tmp_path, "echo second-ran", "second")
        procs.append(second)
        time.sleep(3)
        assert second.poll() is None, "second run did not wait for the lane"
        assert docker_log(tmp_path).count("DROP DATABASE") == drops_before, (
            "second run wiped the lane mid-run"
        )
        release.touch()
        first.wait(timeout=60)
        second.wait(timeout=60)
        err = (tmp_path / "second.err").read_text()
        assert second.returncode == 0, err
        assert "second-ran" in (tmp_path / "second.out").read_text()
        assert "waiting for it to finish" in err
    finally:
        release.touch()
        _stop(procs)


def test_an_exec_on_other_flags_waits_instead_of_replacing_a_database_in_use(
    tmp_path: Path,
) -> None:
    # Two checkouts of different commits share a lane; the newer flags must not cost the first its server.
    release = tmp_path / "release"
    started = tmp_path / "started"
    first = _popen_exec(
        tmp_path, f"touch {started}; while [ ! -f {release} ]; do sleep 0.1; done", "first"
    )
    procs = [first]
    try:
        for _ in range(100):
            if started.exists():
                break
            time.sleep(0.1)
        assert started.exists(), "first run never reached its command"
        (tmp_path / "label-gaia-test-postgres-3").write_text("stale-fingerprint\n")
        (tmp_path / "docker.log").unlink()
        second = _popen_exec(tmp_path, "echo second-ran", "second")
        procs.append(second)
        for _ in range(100):
            if "waiting for it to finish" in (tmp_path / "second.err").read_text():
                break
            time.sleep(0.1)
        assert "waiting for it to finish" in (tmp_path / "second.err").read_text()
        assert "rm -f gaia-test-postgres-3" not in docker_log(tmp_path)
        release.touch()
        second.wait(timeout=60)
        assert second.returncode == 0, (tmp_path / "second.err").read_text()
        assert "rm -f gaia-test-postgres-3" in docker_log(tmp_path)
    finally:
        release.touch()
        _stop(procs)


def test_the_lane_lock_is_owned_by_the_command_itself(tmp_path: Path) -> None:
    # A SIGKILL to a supervising shell would leave the command running on a lane that looks free.
    lock = tmp_path / "gaia-test-services-lane-3.lock"
    proc = run(tmp_path, "exec", "--", "bash", "-c", f'echo "$$ $(readlink {lock})"')
    assert proc.returncode == 0, proc.stderr
    command_pid, owner = proc.stdout.strip().splitlines()[-1].split()
    assert owner == command_pid


def test_exec_takes_over_a_lane_whose_owner_died(tmp_path: Path) -> None:
    lock = tmp_path / "gaia-test-services-lane-3.lock"
    lock.symlink_to("999999")
    proc = run(tmp_path, "exec", "--", "bash", "-c", "echo ran")
    assert proc.returncode == 0, proc.stderr
    assert str(lock.readlink()) != "999999"


def test_waiters_on_a_dead_owners_lane_run_one_after_the_other(tmp_path: Path) -> None:
    """Two waiters reaping the same dead lock must not delete the lock the first one just took."""
    (tmp_path / "gaia-test-services-lane-3.lock").symlink_to("999999")
    log = tmp_path / "order.log"
    body = f"echo start >> {log}; sleep 1; echo end >> {log}"
    procs = [_popen_exec(tmp_path, body, f"waiter{i}") for i in range(2)]
    try:
        for proc in procs:
            proc.wait(timeout=120)
    finally:
        _stop(procs)
    assert [proc.returncode for proc in procs] == [0, 0]
    assert log.read_text().split() == ["start", "end", "start", "end"]


def test_exec_clears_a_reaper_mutex_left_by_a_dead_reaper(tmp_path: Path) -> None:
    lock = tmp_path / "gaia-test-services-lane-3.lock"
    lock.symlink_to("999999")
    mutex = tmp_path / "gaia-test-services-lane-3.lock.reap"
    mutex.mkdir()
    two_minutes_ago = time.time() - 120
    os.utime(mutex, (two_minutes_ago, two_minutes_ago))
    proc = run(tmp_path, "exec", "--", "bash", "-c", "echo ran")
    assert proc.returncode == 0, proc.stderr
    assert str(lock.readlink()) != "999999"
    assert not mutex.exists()


def test_a_dead_lock_only_another_account_can_delete_fails_at_once(tmp_path: Path) -> None:
    """A lock left in /tmp by another account of the machine made every later run spin forever."""
    lock = tmp_path / "gaia-test-services-lane-3.lock"
    lock.symlink_to("999999")
    make_env(tmp_path)
    refusing_rm = tmp_path / "bin" / "rm"
    refusing_rm.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in *lane-3.lock) echo "rm: Operation not permitted" >&2; exit 1 ;; esac\n'
        'exec /bin/rm "$@"\n'
    )
    refusing_rm.chmod(0o755)
    waiting = _popen_exec(tmp_path, "echo ran", "blocked")
    try:
        assert waiting.wait(timeout=30) == 1
    finally:
        _stop([waiting])
    err = (tmp_path / "blocked.err").read_text()
    assert f"rm {lock}" in err
    assert "pid 999999" in err
    assert f"user {getpass.getuser()}" in err
    assert "RUNNER_INDEX" in err
    assert "ran" not in (tmp_path / "blocked.out").read_text().splitlines()
    assert not (tmp_path / "gaia-test-services-lane-3.lock.reap").exists()


def test_a_live_owner_of_another_account_keeps_its_lane(tmp_path: Path) -> None:
    # Pid 1 is alive and root's: `kill -0` refuses to signal it, which read as dead.
    lock = tmp_path / "gaia-test-services-lane-3.lock"
    lock.symlink_to("1")
    proc = run(tmp_path, "exec", "--", "echo", "ran", GAIA_TEST_LANE_WAIT_SECS="2")
    assert proc.returncode == 1
    assert "still held by pid 1" in proc.stderr
    assert str(lock.readlink()) == "1"


# --- the RabbitMQ probe that a root exec poisons ----------------------------


def _rabbit_calls(tmp_path: Path, command: str) -> list[str]:
    return [
        line
        for line in docker_log(tmp_path).splitlines()
        if line.startswith("exec") and command in line
    ]


def _hang_rabbit(tmp_path: Path, calls: int) -> None:
    (tmp_path / "rabbit-hangs").write_text(f"{calls}\n")


def test_every_rabbitmqctl_call_carries_its_own_timeout(tmp_path: Path) -> None:
    proc = run(tmp_path, "prepare", GAIA_RABBITMQ_CALL_TIMEOUT_SECS="1")
    assert proc.returncode == 0, proc.stderr
    calls = [line for line in docker_log(tmp_path).splitlines() if "rabbitmqctl" in line]
    assert calls
    for line in calls:
        assert line.count("rabbitmqctl") == line.count("rabbitmqctl --timeout 1 -q"), line


def test_a_rabbitmq_call_that_hangs_once_is_retried_and_the_lane_prepares(
    tmp_path: Path,
) -> None:
    _hang_rabbit(tmp_path, 1)
    proc = run(
        tmp_path,
        "prepare",
        GAIA_RABBITMQ_CALL_TIMEOUT_SECS="1",
        GAIA_RABBITMQ_EXEC_BOUND_SECS="2",
    )
    assert proc.returncode == 0, proc.stderr
    assert len(_rabbit_calls(tmp_path, "list_vhosts")) == 2
    assert (
        "RabbitMQ: deleting the vhosts under gaia_test on lane 3 gave no answer in 2s (attempt 1/2)"
        in proc.stderr
    )


def test_a_rabbitmq_call_that_hangs_twice_fails_prepare_naming_the_step_and_lane(
    tmp_path: Path,
) -> None:
    _hang_rabbit(tmp_path, 2)
    proc = run(
        tmp_path,
        "prepare",
        GAIA_RABBITMQ_CALL_TIMEOUT_SECS="1",
        GAIA_RABBITMQ_EXEC_BOUND_SECS="2",
    )
    assert proc.returncode != 0
    assert "RabbitMQ: deleting the vhosts under gaia_test on lane 3 hung twice" in proc.stderr
    assert _rabbit_calls(tmp_path, "import_definitions") == []
    assert not env_file(tmp_path, 3).exists()


def test_rabbitmq_is_always_execed_as_the_rabbitmq_user(tmp_path: Path) -> None:
    # A plain exec runs as root, creates a root-owned .erlang.cookie during
    # boot and crashes the server with eacces (docker-library/rabbitmq#318).
    run(tmp_path, "up")
    run(tmp_path, "prepare")
    execs = [line for line in docker_log(tmp_path).splitlines() if line.startswith("exec")]
    assert any("gaia-test-rabbitmq-3" in line for line in execs)
    for line in execs:
        if "gaia-test-rabbitmq-3" in line:
            assert "-u rabbitmq" in line, line


# --- a probe that never answers must not hang the lane ----------------------

# Short windows so a hung probe fails in seconds, not the 90s a real boot gets.
FAST_PROBES = {
    "GAIA_TEST_SERVICES_READY_TIMEOUT_SECS": "2",
    "GAIA_TEST_SERVICES_PROBE_TIMEOUT_SECS": "1",
}
HANG_BOUND_SECS = 45


def run_bounded(
    tmp_path: Path, *args: str, **extra: str
) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=make_env(tmp_path, **FAST_PROBES, **extra),
        capture_output=True,
        text=True,
        timeout=HANG_BOUND_SECS,
        check=False,
        cwd=CI.parent.parent,
    )
    return proc, time.monotonic() - start


def test_a_rabbitmq_probe_that_never_answers_fails_loud_instead_of_hanging(
    tmp_path: Path,
) -> None:
    (tmp_path / "hang-rabbitmqctl").touch()
    proc, elapsed = run_bounded(tmp_path, "up")
    assert proc.returncode == 1
    assert elapsed < HANG_BOUND_SECS
    assert "RabbitMQ" in proc.stderr
    assert "docker restart" in proc.stderr


def test_a_broker_that_pings_but_cannot_declare_a_vhost_is_not_ready(tmp_path: Path) -> None:
    """Regression: `rabbitmq-diagnostics ping` passed on a broken metadata store; every run then died after 30 vhost attempts."""
    (tmp_path / "rabbit-store-broken").touch()
    proc, _ = run_bounded(tmp_path, "up")
    assert proc.returncode == 1
    assert "attempts" not in proc.stderr
    assert "gaia-test-rabbitmq" in proc.stderr
    assert "docker rm -f" in proc.stderr


def test_the_readiness_check_asks_the_broker_once(tmp_path: Path) -> None:
    """Three calls took 9.4 of the 10 seconds a check gets, so a loaded machine deleted a healthy broker."""
    run(tmp_path, "up")
    (tmp_path / "docker.log").unlink()
    proc = run(tmp_path, "up")
    assert "already healthy" in proc.stdout
    calls = [line for line in docker_log(tmp_path).splitlines() if "-u rabbitmq" in line]
    assert len(calls) == 1, calls


def test_the_readiness_check_writes_nothing_while_the_broker_boots(tmp_path: Path) -> None:
    """Regression: a vhost added during boot left the broker without its guest user, and every import failed."""
    run(tmp_path, "up")
    probes = [line for line in docker_log(tmp_path).splitlines() if "rabbit_vhost:add" in line]
    assert probes
    for line in probes:
        assert "true = rabbit:is_running()" in line.split("rabbit_vhost:add")[0], line


def test_up_waits_past_the_setup_server_a_new_postgres_runs_first(tmp_path: Path) -> None:
    """Regression: the socket said ready, Postgres restarted, and creating gaia_test failed."""
    (tmp_path / "pg-setup-probes").write_text("2")
    proc, _ = run_bounded(tmp_path, "up", "--services=postgres")
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "pg-setup-probes").read_text().strip() == "0"


def test_a_hung_probe_on_a_healthy_looking_set_does_not_block_up(tmp_path: Path) -> None:
    run(tmp_path, "up")
    (tmp_path / "hang-redis-cli").touch()
    proc, _ = run_bounded(tmp_path, "up")
    assert proc.returncode == 1
    assert "Redis" in proc.stderr


# --- one home for the image pins --------------------------------------------


def test_service_image_digests_live_in_exactly_one_place(tmp_path: Path) -> None:
    repo = CI.parent.parent
    holders = set()
    for path in repo.glob("scripts/**/*.sh"):
        if "sha256:" in path.read_text() and "_IMAGE=" in path.read_text():
            holders.add(path.relative_to(repo).as_posix())
    assert holders == {"scripts/ci/lib/service-images.sh"}, holders


@pytest.mark.parametrize("lane", ["12", "0", "4"])
def test_ports_lists_every_port_a_lanes_env_contract_names(tmp_path: Path, lane: str) -> None:
    # wt_env.py reserves exactly this list, so a port it misses is one a worktree can take.
    proc = run(tmp_path, "prepare", lane, RUNNER_INDEX=lane)
    assert proc.returncode == 0, proc.stderr
    contract = env_file(tmp_path, int(lane)).read_text()
    named = set(re.findall(r"localhost:(\d+)", contract)) | set(
        re.findall(r"^\w+_PORT=(\d+)$", contract, re.MULTILINE)
    )

    listed = run(tmp_path, "ports").stdout.split()

    assert named
    assert named <= set(listed), sorted(named - set(listed))


def test_services_only_boots_and_prepares_only_the_requested_subset(tmp_path: Path) -> None:
    up = run(tmp_path, "up", GAIA_TEST_SERVICES_ONLY="postgres")
    assert up.returncode == 0, up.stderr
    prepared = run(tmp_path, "prepare", GAIA_TEST_SERVICES_ONLY="postgres")
    assert prepared.returncode == 0, prepared.stderr
    log = docker_log(tmp_path)
    assert "gaia-test-postgres-3" in log
    assert "gaia-test-redis-3" not in log
    assert "gaia-test-rabbitmq-3" not in log
    contract = env_file(tmp_path, 3).read_text()
    assert "POSTGRES_URL=" in contract
    assert "REDIS_URL=" not in contract
    assert "RABBITMQ_URL=" not in contract
    assert 'GAIA_TEST_CONTAINERS="gaia-test-postgres-3"' in contract


def test_keep_schema_db_preserves_scratch_database_across_db_gates(tmp_path: Path) -> None:
    (tmp_path / "include-schema-db").touch()
    proc = run(tmp_path, "prepare", GAIA_TEST_SERVICES_ONLY="postgres", GAIA_KEEP_SCHEMA_DB="1")
    assert proc.returncode == 0, proc.stderr
    log = docker_log(tmp_path)
    assert 'DROP DATABASE IF EXISTS "gaia_test_schema"' not in log
    assert 'DROP DATABASE IF EXISTS "gaia_test_r4_pgrepo_abcd1234_gw0"' in log


def test_cleaning_keeps_the_newest_migrated_templates(tmp_path: Path) -> None:
    """Dropped with the rest, every run migrated a new one from nothing."""
    proc = run(tmp_path, "prepare", GAIA_TEST_SERVICES_ONLY="postgres")
    assert proc.returncode == 0, proc.stderr
    (listed,) = [
        line
        for line in docker_log(tmp_path).splitlines()
        if "SELECT datname FROM pg_database" in line
    ]
    assert re.search(r"NOT IN \(SELECT .*_tpl.*ORDER BY oid DESC LIMIT \d+\)", listed), listed


def test_prebuilt_postgres_ci_image_is_tagged_when_hash_matches(tmp_path: Path) -> None:
    pg_hash = run(tmp_path, "postgres-hash").stdout.strip()
    assert len(pg_hash) == 16
    remote_key = "ghcr.io_theexperiencecompany_gaia-postgres_ci"
    (tmp_path / f"pghash-{remote_key}").write_text(f"{pg_hash}\n")
    up = run(tmp_path, "up", GAIA_TEST_SERVICES_ONLY="postgres")
    assert up.returncode == 0, up.stderr
    log = docker_log(tmp_path)
    assert "tag ghcr.io/theexperiencecompany/gaia-postgres:ci gaia-postgres:ci" in log
    assert "\nbuild " not in "\n" + log
