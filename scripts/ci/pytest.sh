#!/usr/bin/env bash
# pytest.sh — everything about RUNNING the Python suite in CI.
#
# Subcommands:
#   timings                  Download the seconds per test file recent merge queue runs
#                            recorded, for `slices` (detect runs it in the background).
#   slices                   Plan the pooled slices (lib/test_slices.py: unit-*,
#                            contracts-*) by the newest of those timings, then print
#                            the matrices (lib/test-slices.json)
#                            as GITHUB_OUTPUT lines: `python_slices=<json names>` for
#                            the slices that need no browser engine,
#                            `engine_slices=<json names>` for those that do (they
#                            wait on the obscura-bin build), and `slice_defs=<json>`
#                            mapping each listed name to its definition. A name, not
#                            the object, is the matrix value so the job row reads
#                            `test-python (unit-a)`. Whether a tier runs test-python at all
#                            is detect's job list, not this output.
#   slice                    Run one test-python slice, either whole or on the
#                            test-impact selection this job's `test_impact.py
#                            select` wrote. Reads its inputs from the env. In
#                            the merge queue a red run's failures the diff
#                            cannot reach are retried once (`test_impact.py
#                            retry-scope` decides) and named in the verdict.
#   files [--validate-only] Run the test files named in TEST_FILES (space-separated paths
#                            under apps/api/tests, with or without the `apps/api/` prefix)
#                            as one `test-remote` slice: `mise test:remote`'s run, on
#                            test-remote.yml. Every path is checked to exist, and to hold
#                            nothing a shell or pytest could read as more than a path;
#                            --validate-only stops there.
#   shared-suite             Run libs/shared/py/tests (the unit-b slice's "after").
#   contract-fuzz            Run the schemathesis API fuzz. A manual run only: ci.yml
#                            dispatch with `contract_fuzz`, on the integration slice.
#   flake-gate <cmd...>      Run a pytest command under pytest-rerunfailures: a
#                            failure reruns once, and one that passes only on
#                            the rerun fails a PR (warns in the queue/master).
#   regression-proof [--services true|false] [--lane L] <base>
#                            Prove the NEW @pytest.mark.regression tests in this
#                            diff FAIL on <base-ref> — red-first, mechanically.
#                            --services false proves only the files service-free
#                            slices own (lint-python, on every push), true the
#                            rest (the integration slice, in the queue); unset,
#                            every changed file. --lane names the verdict.
#
# Env contract:
#   timings           TEST_TIMINGS_DIR, GITHUB_REPOSITORY, GH_TOKEN.
#   slices            TEST_TIMINGS_DIR holds what `timings` downloaded (without it the
#                     pools split by file count); CI_TIER other than full reads none.
#   files             TEST_FILES, and XDIST_N (the slice's own requirements) to run.
#   slice             SLICE_NAME, SLICE_PATHS, XDIST_N (all required);
#                     SLICE_SERVICES (a test's time limit), SLICE_IGNORE, COVERAGE, COV_CONTEXT, RUNNER_TEMP,
#                     GITHUB_EVENT_NAME and GITHUB_RUN_ID (the queue's retry).
#   flake-gate        FLAKE_REPORT=<file> receives the JSON list of tests that passed
#                     only on the rerun (verdict.py flaky-tests).
#   flake-gate        FLAKE_GATE_SELECTION=1 when a test-impact selection chose the
#                     tests (an empty run then passes); the arguments ARE the
#                     pytest command line.
#   regression-proof  none, but needs a fetch-depth: 0 checkout (it does
#                     `git worktree add <base>`) and a synced .venv in the main
#                     checkout (setup-python-test-env leaves one).
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

# ── slices ────────────────────────────────────────────────────────────────
# lib/test-slices.json is the ONE definition of the slices: ci.yml's
# test-python matrices read it through this subcommand. Why the shares look the way they do:
#   * workers sum to the box (16 threads): the lanes start together, so a
#     runtime probe sees zero neighbours and each took 16 (measured 2026-08-28).
#   * integration's wall is flat from 6 to 16 workers (it waits on services);
#     its share went to unit-b (~30 s fixed + ~270 CPU-s / n).
#   * slices with a "pool" share that pool's folders, and each run packs the files
#     into them by measured seconds. unit is four: one slice in two parts took
#     370 s on a runner, 100 s of it loading the app before the first test.
#   * render is integration's ~450 Chromium renders (tests/integration/render),
#     split out because they are CPU-bound: 11 min serial on an M5, which
#     doubled integration's wall. services "true" keeps their regression-proof
#     in the services tier, whose integration slice installs Chromium.
#   * bridge is serial (workers 0): the device-bridge e2e TRUNCATEs a shared
#     Postgres table, which another worker's fixture would wipe mid-test.
#   * contexts "false" (unit): coverage on sys.monitoring, which keeps no per-test
#     map, so the queue's unmapped retry never applies: a flaky unit test gets fixed.
#   * packages: the pnpm filter of the Node packages a slice runs, "" for none: bridge
#     the real `gaia bridge` CLI, integration-runtime the artifact validator it builds,
#     browser the real bot.
#   * browser runs 2 workers, each booting a whole stack (API, two hosts, and the
#     real bot, gaia-sim serve, which needs node). The bot is the one consumer of
#     its outbound queue, as in production, so each worker's stack is on its own
#     vhost (test-services.sh provisions one per worker). 25 min leaves the GitHub
#     VM a slow boot and a flake-gate rerun. Building Obscura is not in it: ci.yml's
#     obscura-bin job builds it (cold: tens of minutes) and the engine slices
#     wait on that job.
# A test file moved with its module keeps under half its old text (scout extract -> reader: 47%),
# below git's default 50% rename cut; its marks must still be read against the old path.
MOVED_TEST_SIMILARITY="40%"

cmd_timings() {
  PYTHONPATH="$SCRIPT_DIR" python3 -m lib.test_slices history
}

cmd_slices() {
  PYTHONPATH="$SCRIPT_DIR" python3 -m lib.test_slices
}

# ── slice ─────────────────────────────────────────────────────────────────
# Node ids can contain spaces and brackets (parametrised tests), so the
# selection is read into a bash array and never round-tripped through an
# unquoted shell expansion or a workflow expression.
cmd_slice() {
  cd "$REPO_ROOT/apps/api"

  local SLICE SELECTED SCRATCH SELECTION JUNIT
  SLICE="${SLICE_NAME:?SLICE_NAME required}"
  # Asked, never derived (the `verdict.py dir` rule): on a runner it is under
  # $RUNNER_TEMP, which is per-job, so a PR job's selection left in the box's
  # persistent workspace can never narrow a later master run.
  SELECTED="$(cd "$REPO_ROOT" && python3 "$SCRIPT_DIR/test_impact.py" selection-path --slice "$SLICE")"
  # Per-job scratch: /tmp is shared by every runner instance on the home
  # box, and twenty lanes writing /tmp/pytest-<slice>.time clobber each other.
  SCRATCH="${RUNNER_TEMP:-/tmp}"
  # Removed before the run: when pytest dies before writing its report, the
  # verdict must say so rather than read an earlier job's report as this one's.
  JUNIT="$SCRATCH/pytest-$SLICE.xml"
  rm -f "$JUNIT"

  # The selection is trusted only when this job's `test_impact.py select` wrote
  # it. No file means the selector did not run (or was skipped) — that is ALL,
  # stated explicitly. Off a runner the file lives in the checkout, so one that
  # predates this run by hours is ignored for the same reason: a stale
  # selection silently skips tests, running everything never does.
  SELECTION="ALL"
  if [ ! -f "$SELECTED" ]; then
    echo "Python tests ($SLICE): no $SELECTED — running ALL (no test-impact selection for this job)"
  elif [ -n "$(find "$SELECTED" -mmin +360 -print -quit 2>/dev/null)" ]; then
    ci_warn "$SELECTED is older than 6h (stale from a previous job?) — ignoring it and running ALL"
  elif [ "$(head -n1 "$SELECTED")" = "ALL" ]; then
    echo "Python tests ($SLICE): selection says ALL"
  else
    SELECTION="FILE"
  fi

  local TARGETS=()
  if [ "$SELECTION" = "FILE" ]; then
    while IFS= read -r line; do [ -n "$line" ] && TARGETS+=("$line"); done <"$SELECTED"
    if [ ${#TARGETS[@]} -eq 0 ]; then
      ci_verdict --lane "test-python/$SLICE" --status skip \
        --summary "test impact selected 0 tests — the diff reaches none of this slice's paths"
      exit 0
    fi
    echo "Python tests ($SLICE): running ${#TARGETS[@]} selected targets"
  else
    # shellcheck disable=SC2206 # deliberate word splitting: a space-separated path list
    TARGETS=(${SLICE_PATHS:?SLICE_PATHS required})
  fi

  local EXTRA=()
  if [ -n "${SLICE_IGNORE:-}" ]; then
    # shellcheck disable=SC2206 # same: SLICE_IGNORE is a flag list, not one argument
    EXTRA=(${SLICE_IGNORE})
  fi
  # Plugin auto-discovery off, explicit list on: opik alone is ~4 s of import and
  # schemathesis ~2 s, and no slice uses either. A fixture that goes missing after a
  # dependency change means its plugin belongs in this list.
  export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
  # A plugin named by -p loads before pytest puts apps/api on sys.path; prepend $PWD so
  # an inherited PYTHONPATH containing another `tests/` package cannot shadow apps/api/tests.
  export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
  EXTRA+=(-p asyncio -p xdist -p timeout -p pytest_mock -p randomly -p pytest_rerunfailures
          -p hypothesis.extra.pytestplugin -p respx.plugin -p time_machine -p anyio.pytest_plugin -p pytest_check)
  # One shuffle, and on master one Hypothesis draw, per commit: unseeded, both
  # changed every run, so a failure came and went on the same commit. The seed
  # is in pytest's header; `--randomly-seed=<n> --hypothesis-seed=<n>` replays it.
  local SEED_SHA="${GITHUB_SHA:-$(git rev-parse HEAD)}"
  local SEED=$((16#${SEED_SHA:0:8}))
  EXTRA+=("--randomly-seed=$SEED" "--hypothesis-seed=$SEED")
  # Per job, emptied first: its lastfailed is what the queue's retry reads, and
  # the box's persistent .pytest_cache holds every earlier job's failures.
  local CACHE="$SCRATCH/pytest-cache-$SLICE"
  rm -rf "$CACHE"
  EXTRA+=(-o "cache_dir=$CACHE")
  # One test's limit, fixtures included: 20 s for unit, 30 s for contracts,
  # 90 s for integration/browser. A test marked with its own timeout keeps it.
  local TEST_SECONDS=20
  if [[ "$SLICE" == contracts-* ]]; then
    TEST_SECONDS=30
  elif [ "${SLICE_SERVICES:-false}" = "true" ]; then
    TEST_SECONDS=90
  fi
  EXTRA+=(--timeout="$TEST_SECONDS")
  # Before the job's cap: a test stuck where that cannot interrupt it still says where.
  EXTRA+=(-o faulthandler_timeout=240)
  # The retry below runs without coverage: it must not erase the slice's data.
  local RETRY_EXTRA=(${EXTRA[@]+"${EXTRA[@]}"})
  # Coverage only where something reads it: the master gate and the test-impact
  # map. A PR run is report-only by design (selection makes the total
  # meaningless), and tracing costs ~35 CPU-points per lane — pure waste there.
  if [ -n "${COVERAGE:-}" ]; then
    # The libraries load before the tracer starts, or it slows every one of their imports.
    EXTRA+=(-p tests.preload_libraries -p pytest_cov --cov=app --cov-report= --cov-fail-under=0)
    if [ -n "${COV_CONTEXT:-}" ]; then
      EXTRA+=(--cov-context="${COV_CONTEXT}")
    fi
  fi

  local WORKERS="${XDIST_N:?XDIST_N required}"
  # Re-entered as a subprocess on purpose: /usr/bin/time measures the whole
  # pytest tree, and the gate needs its own exit status through the pipe.
  # `set +e` around it because the verdict below must be written on the FAILING
  # path above all: that is the run whose findings somebody has to go read.
  # GNU time on the Linux runners; macOS has BSD time, whose -l is the same report.
  local measure=(/usr/bin/time -v)
  /usr/bin/time -v true >/dev/null 2>&1 || measure=(/usr/bin/time -l)
  local rc=0
  set +e
  FLAKE_GATE_SELECTION="$([ "$SELECTION" = "FILE" ] && echo 1)" \
    "${measure[@]}" bash "$SCRIPT_DIR/pytest.sh" flake-gate \
    uv run --frozen pytest -p tests._harness.forks --forks "$WORKERS" \
    "${TARGETS[@]}" ${EXTRA[@]+"${EXTRA[@]}"} \
    --tb=short -q \
    --junitxml="$JUNIT" --durations=30 2>&1 \
    | stdbuf -oL cut -c-20000 | tee "${SCRATCH}/pytest-${SLICE}.time"
  rc=${PIPESTATUS[0]}
  set -e
  # cut: the Actions runner handles step output line by line (regex matchers,
  # console upload); a single multi-MB line — a parametrize id carrying a 2 MB
  # string in --durations, measured 2026-08-29 — spun Runner.Worker at 100 %
  # CPU until the job timeout. 20k chars keeps every real traceback intact.
  # stdbuf -oL: writing to a pipe, cut holds 4 KB before passing anything on, so a
  # lane cancelled at its cap lost everything it had said (the browser slice, 19 min, blank).

  # The merge queue retries, once, failures the group's diff cannot reach
  # (test_impact.py retry-scope decides), in a fresh serial process: nothing the
  # first run's worker held in memory survives into it. Fetch the impact map
  # lazily ONLY on failure so green merge-queue batches make zero map API calls.
  local RETRY_IDS="$SCRATCH/pytest-$SLICE-retry.txt" RETRY_JUNIT="$SCRATCH/pytest-$SLICE-retry.xml"
  local RETRIED=()
  rm -f "$RETRY_JUNIT"
  if [ "$rc" -ne 0 ] && [ "${CI_EVENT:-}" = "merge_group" ] \
      && [ "${SLICE_CONTEXTS:-}" = "true" ] && [ "$SLICE" != "bridge" ] \
      && [ "${SLICE_ENGINES:-}" != "true" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
    (cd "$REPO_ROOT" && python3 "$SCRIPT_DIR/test_impact.py" fetch) || true
  fi
  # A decider that crashes retries nothing; the slice stays red and says why.
  if [ "$rc" -ne 0 ] && ! (cd "$REPO_ROOT" && python3 "$SCRIPT_DIR/test_impact.py" retry-scope \
      --slice "$SLICE" --lastfailed "$CACHE/v/cache/lastfailed" --out "$RETRY_IDS"); then
    printf '::error::%s\n' "test_impact.py retry-scope crashed (traceback above); nothing was retried" >&2
    rm -f "$RETRY_IDS"
  fi
  if [ "$rc" -ne 0 ] && [ -s "$RETRY_IDS" ]; then
    local RETRY_TESTS=()
    while IFS= read -r line; do [ -n "$line" ] && RETRY_TESTS+=("$line"); done <"$RETRY_IDS"
    local retry_rc=0
    set +e
    uv run --frozen pytest -n 0 "${RETRY_TESTS[@]}" ${RETRY_EXTRA[@]+"${RETRY_EXTRA[@]}"} \
      --tb=short -q --junitxml="$RETRY_JUNIT" 2>&1 | stdbuf -oL cut -c-20000
    retry_rc=${PIPESTATUS[0]}
    set -e
    RETRIED=(--retried "$RETRY_JUNIT" --run-id "${GITHUB_RUN_ID:-local}")
    if [ "$retry_rc" -eq 0 ]; then
      ci_warn "merge queue: ${#RETRY_TESTS[@]} test(s) the diff cannot reach failed, then passed on one retry (run ${GITHUB_RUN_ID:-local}): ${RETRY_TESTS[*]}"
      rc=0
    fi
  fi

  # The verdict, from the JUnit the run already wrote: every failed test at its
  # own file and line, with the assertion tail attached. Before this, the only
  # statement this lane made about itself was the last hundred lines of a 20k
  # line log — and it emitted no annotations at all, so a red slice showed
  # nothing on the PR's Files tab. --path-prefix because pytest records paths
  # relative to apps/api and an annotation on a path GitHub cannot resolve
  # renders nowhere.
  local SLOW_BUDGET=()
  case "$SLICE" in
    unit-*)
      SLOW_BUDGET=(--max-test-seconds 8)
      [ -f "$REPO_ROOT/scripts/ci/baselines/slow-tests.txt" ] \
        && SLOW_BUDGET+=(--slow-baseline "$REPO_ROOT/scripts/ci/baselines/slow-tests.txt")
      ;;
    contracts-*)
      SLOW_BUDGET=(--max-test-seconds 15)
      [ -f "$REPO_ROOT/scripts/ci/baselines/slow-tests.txt" ] \
        && SLOW_BUDGET+=(--slow-baseline "$REPO_ROOT/scripts/ci/baselines/slow-tests.txt")
      ;;
  esac
  uv run --no-project "$SCRIPT_DIR/verdict.py" pytest-verdict \
    "$JUNIT" --lane "test-python/$SLICE" \
    --path-prefix apps/api/ --exit-code "$rc" ${RETRIED[@]+"${RETRIED[@]}"} \
    --timings "$SCRATCH/test-timings-$SLICE.json" ${SLOW_BUDGET[@]+"${SLOW_BUDGET[@]}"}

  [ "$rc" -eq 0 ] || exit "$rc"
  ci_ok "Python tests ($SLICE): OK (workers=$XDIST_N coverage=${COVERAGE:-off})"
}

# ── files ─────────────────────────────────────────────────────────────────
# The test paths `mise test:remote` hands the workflow, run as one slice so the
# plugin list, seed, flake gate, JUnit and verdict are the integration slice's own.
# A path is a repo file or directory under apps/api/tests and nothing else: no
# node ids, flags or `..`, because the list reaches pytest as arguments.
TEST_FILE_PATH='^(apps/api/)?(tests(/[A-Za-z0-9_./-]+)?)$'

cmd_files() {
  local validate_only=0
  case "${1:-}" in
    --validate-only) validate_only=1 ;;
    "") ;;
    *) echo "usage: pytest.sh files [--validate-only]" >&2; exit 2 ;;
  esac
  local token paths=()
  # Unquoted on purpose, with globbing off: `*` in a token must fail the pattern, not expand.
  set -f
  for token in ${TEST_FILES:-}; do
    if ! [[ "$token" =~ $TEST_FILE_PATH ]] || [[ "$token" == *..* ]] || [[ "$token" == *//* ]]; then
      echo "::error::test-remote: '$token' is not a path under apps/api/tests" >&2
      exit 2
    fi
    if [ ! -e "$REPO_ROOT/apps/api/${BASH_REMATCH[2]}" ]; then
      echo "::error::test-remote: ${BASH_REMATCH[2]} does not exist at this ref (is it pushed?)" >&2
      exit 2
    fi
    paths+=("${BASH_REMATCH[2]}")
  done
  set +f
  if [ ${#paths[@]} -eq 0 ]; then
    echo "::error::test-remote: TEST_FILES names no test path" >&2
    exit 2
  fi
  [ "$validate_only" -eq 0 ] || { echo "test-remote: ${#paths[@]} path(s): ${paths[*]}"; return 0; }
  SLICE_NAME=test-remote SLICE_PATHS="${paths[*]}" cmd_slice
}

# ── flake-gate ────────────────────────────────────────────────────────────
# Exit codes: 0 all green; whatever pytest returns on a genuine/coverage
# failure (1 for both); 1 flaky.
# ── shared-suite ──────────────────────────────────────────────────────────
# Its OWN pytest invocation, never a slice path. gaia-shared lives under
# libs/, and handing pytest paths from two trees at once moves rootdir to the
# repo root — apps/api/pytest.ini stops being the inifile, so asyncio_mode=auto
# and the marker registrations vanish and the entire slice dies (measured: 2145
# failed, 891 errors, run 33301137881). A separate run keeps each invocation's
# rootdir and ini intact.
cmd_shared_suite() {
  cd "$REPO_ROOT/apps/api"
  # libs/ has no pytest config of its own: -c gives the suite apps/api's
  # markers, --strict-markers, timeout and warning filters. The catalog file is
  # the ci:analytics-contract check, whose inputs include every emitter source.
  uv run --frozen pytest -c pytest.ini ../../libs/shared/py/tests \
    --ignore=../../libs/shared/py/tests/test_analytics_catalog.py --tb=short -q
  ci_ok "gaia-shared tests: OK"
}

# ── contract-fuzz ─────────────────────────────────────────────────────────
# Its own run, not a slice member: it boots a REAL server and must run serially
# and isolated, and the slice runs exclude `-m schemathesis` (the plugin costs
# ~2 s of import per xdist worker on lanes that never use it). It rides the
# integration slice because that is the lane with the services up, and only a
# workflow_dispatch with `contract_fuzz` runs it (locally: nx run api:test:schemathesis).
# A fresh database makes the server embed the builtin catalog on CPU before it serves:
# 130 tools took 223 s on a 4-vCPU runner (run 47527397702), the whole seed past 300 s.
cmd_contract_fuzz() {
  cd "$REPO_ROOT/apps/api"
  USE_REAL_SERVICES=1 SCHEMA_FUZZ_BOOT_TIMEOUT=900 bash "$SCRIPT_DIR/pytest.sh" flake-gate \
    uv run --frozen pytest tests/integration/real/test_schemathesis.py -q --tb=short \
    -m schemathesis -p schemathesis --override-ini=addopts=--strict-markers --timeout=1200
  ci_ok "Schemathesis: OK"
}

cmd_flake_gate() {
  [ "$#" -gt 0 ] || { echo "usage: pytest.sh flake-gate <pytest-command...>" >&2; exit 2; }

  # pytest-rerunfailures reruns each failing test once, in its own worker. A test
  # that passes only on the rerun proved the code fine and the test not: on a PR
  # push that still fails the lane (--fail-on-flaky, exit 7), since a human is
  # there to stabilise it. In the merge queue and on master it warns, because
  # failing costs a whole group run and ejects a PR that just proved itself.
  # --rerun-show-tracebacks prints each first attempt's failure: without it only the
  # rerun's is shown, and a rerun that fails differently hides why the test failed.
  # -rR lists each rerun test by node id, which FLAKE_REPORT's reader needs.
  local flaky=(--reruns 1 --rerun-show-tracebacks -rR) rc out
  case "${CI_EVENT:-${GITHUB_EVENT_NAME:-}}" in
    merge_group | push) ;;
    *) flaky+=(--fail-on-flaky) ;;
  esac
  out="$(mktemp)"
  trap 'rm -f "$out"' EXIT
  set +e
  "$@" "${flaky[@]}" 2>&1 | tee "$out"
  rc=${PIPESTATUS[0]}
  set -e

  # The flaky tests as JSON, for `verdict.py flaky-issues` to track. Written on a
  # red run too (a flake beside a genuine failure is still a flake), and never
  # able to change the gate's own answer.
  if [ -n "${FLAKE_REPORT:-}" ]; then
    python3 "$SCRIPT_DIR/verdict.py" flaky-tests "$out" --out "$FLAKE_REPORT" ||
      ci_warn "flake report not written; this run's flaky tests will not be tracked"
  fi

  case "$rc" in
    0)
      if grep -qE '[0-9]+ rerun' "$out"; then
        printf '::warning::%s\n' "FLAKY TESTS (passed on rerun, not blocking this run): see the RERUN lines above" >&2
      fi
      exit 0
      ;;
    5)
      # Nothing collected. Only a test-impact selection can be legitimately empty
      # (its tests all deselected by the slice's -m); a whole slice or a marker run
      # that collects nothing has a broken path or marker.
      if [ "${FLAKE_GATE_SELECTION:-}" = "1" ]; then
        printf '::notice::%s\n' "The selected tests were all deselected by this slice's markers. Passing; if you expected tests here, the selection is what to check." >&2
        exit 0
      fi
      echo "::error::pytest collected no tests — a slice path or -m marker matches nothing" >&2
      exit 5
      ;;
    7)
      printf '::error::%s\n' "FLAKY TESTS DETECTED — passed only on rerun: see the RERUN lines above" >&2
      exit 1
      ;;
  esac
  exit "$rc"
}

# ── regression-proof ──────────────────────────────────────────────────────
# Exit 0: no changed tests, or all of this diff's NEW regression tests fail on
# base (as they should). Exit 1: one PASSES on base — its fix may be moot.
# Print the base path of $2 from a `git diff -z --name-status --diff-filter=R`
# listing in $1, or $2 itself when the diff did not rename it.
_renamed_from() {
  local status old_path new_path
  while IFS= read -r -d '' status && IFS= read -r -d '' old_path && IFS= read -r -d '' new_path; do
    if [ "$new_path" = "$2" ]; then
      printf '%s' "$old_path"
      return
    fi
  done < "$1"
  printf '%s' "$2"
}

# Print the test file of each node id given, once, in the order they came.
_files_of() {
  printf '%s\n' "${@%%::*}" | awk '!seen[$0]++'
}

cmd_regression_proof() {
  local BASE API_DIR SERVICES="" LANE="regression-proof"
  while [ "$#" -gt 1 ]; do
    case "$1" in
      --services) SERVICES="${2:?--services needs true or false}"; shift 2 ;;
      --lane) LANE="${2:?--lane needs a lane id}"; shift 2 ;;
      *) break ;;
    esac
  done
  BASE="${1:?usage: pytest.sh regression-proof [--services true|false] [--lane L] <base-ref>}"
  API_DIR="$REPO_ROOT/apps/api"

  # git pathspecs are cwd-relative — resolve from the repo root or the
  # `apps/api/tests/...` patterns match nothing when invoked from apps/api.
  cd "$REPO_ROOT"
  echo "regression-proof: base $BASE ($(git rev-parse --short "$BASE"))"

  # git's `**` matches one-or-more dirs, never zero — cover top-level too.
  # --diff-filter=ACMR: skip Deleted files (a deleted test has no base copy to
  # overlay). A failed diff must fail the job, not read as "no changes": hence a
  # plain assignment, whose status set -e sees, and never `< <(git diff …)`,
  # whose status nothing sees. while-read (not mapfile) for macOS bash 3.2.
  local changed=() diff_out
  diff_out="$(git diff --diff-filter=ACMR --name-only "$BASE"...HEAD -- 'apps/api/tests/test_*.py' 'apps/api/tests/**/test_*.py')"
  # Scoped before the base worktree exists, so a tier with nothing to prove costs no checkout.
  if [ -n "$SERVICES" ] && [ -n "$diff_out" ]; then
    # shellcheck disable=SC2086 # deliberate word splitting: test paths hold no spaces
    diff_out="$(python3 "$SCRIPT_DIR/verdict.py" regression-proof-scope --services "$SERVICES" $diff_out)"
  fi
  while IFS= read -r f; do [ -n "$f" ] && changed+=("$f"); done <<< "$diff_out"
  if [ "${#changed[@]}" -eq 0 ]; then
    ci_verdict --lane "$LANE" --status skip \
      --summary "no changed test files${SERVICES:+ in this tier (--services $SERVICES)} — nothing to prove on base"
    exit 0
  fi
  echo "regression-proof: ${#changed[@]} changed test file(s):"
  printf '  %s\n' "${changed[@]}"

  # Resolve the main checkout's python before creating a worktree so we can
  # select NEW @pytest.mark.regression tests first and skip the base worktree
  # checkout + test-tree copy entirely when there are none.
  local MAIN_PY="" VENV_PY="" candidate lock_diff
  for candidate in "$REPO_ROOT/.venv/bin/python" "$API_DIR/.venv/bin/python"; do
    if [ -x "$candidate" ]; then
      MAIN_PY="$candidate"
      break
    fi
  done
  if [ -z "$MAIN_PY" ]; then
    ci_verdict_die --lane "$LANE" --status error \
      --summary "main checkout venv not found under $REPO_ROOT" \
      --advice "setup-python-test-env leaves one; this lane cannot run the base revision without it."
  fi
  VENV_PY="$MAIN_PY"

  # NOT `local`: the EXIT trap below runs when the SHELL exits, by which time a
  # function-local is out of scope — under `set -u` the trap then dies with
  # "WT: unbound variable" and fails the job AFTER the verdict has already
  # printed success, which is how this lane reported a pass as a failure.
  WT=""
  LOG=""
  JUNIT=""
  BASE_COPIES="$(mktemp -d)"
  RUNS=""
  trap '[ -n "$WT" ] && git worktree remove --force "$WT" 2>/dev/null || true; rm -rf "$WT" "$LOG" "$JUNIT" "$BASE_COPIES" "$RUNS"' EXIT

  # Scoped to the `@pytest.mark.regression` tests this PR ADDS, not every marked
  # test in a touched file. Selected BEFORE `git worktree add` so PRs that edit
  # test files without adding new regression marks skip the base checkout and
  # recursive test-tree copy altogether.
  local select_args=() base_copy base_path renames SELECTED
  renames="$(mktemp -p "$BASE_COPIES")"
  git -C "$REPO_ROOT" diff -z --find-renames="$MOVED_TEST_SIMILARITY" --name-status --diff-filter=R "$BASE"...HEAD > "$renames"
  for f in "${changed[@]}"; do
    base_copy="$(mktemp -p "$BASE_COPIES")"
    base_path="$(_renamed_from "$renames" "$f")"
    if git -C "$REPO_ROOT" show "$BASE:$base_path" > "$base_copy" 2>/dev/null; then
      select_args+=("$API_DIR/${f#apps/api/}" "$base_copy")
    else
      select_args+=("$API_DIR/${f#apps/api/}" "$base_copy.missing")
      rm -f "$base_copy"
    fi
  done
  SELECTED="$(mktemp -p "$BASE_COPIES")"
  if ! "$MAIN_PY" "$SCRIPT_DIR/verdict.py" regression-proof-select "${select_args[@]}" > "$SELECTED"; then
    ci_verdict_die --lane "$LANE" --status fail \
      --summary "could not attribute this diff's regression marks to tests" \
      --advice "Put the mark on the test function, its class, the module's pytestmark, or a pytest.param case."
  fi
  local new_regression_ids=()
  while IFS= read -r node_id; do
    [ -n "$node_id" ] && new_regression_ids+=("${node_id#"$API_DIR"/}")
  done < "$SELECTED"
  if [ "${#new_regression_ids[@]}" -eq 0 ]; then
    ci_verdict --lane "$LANE" --status skip \
      --summary "no NEW @pytest.mark.regression tests in this diff — nothing to prove"
    exit 0
  fi
  echo "regression-proof: ${#new_regression_ids[@]} new regression test(s) to prove on base:"
  printf '  %s\n' "${new_regression_ids[@]}"

  WT="$(mktemp -d)"
  LOG="$(mktemp)"
  # Bare mktemp, no -t template: BSD/macOS appends the random suffix for you, GNU
  # requires the template to spell out at least three X's and errors otherwise —
  # which is exactly how this failed on the Linux runner while working locally.
  JUNIT="$(mktemp)"
  RUNS="$(mktemp -d)"

  git worktree add --detach "$WT" "$BASE" >/dev/null

  # Overlay the PR's WHOLE test tree and pytest.ini, not just the changed files.
  # The boundary that makes this meaningful is tests-vs-product: the harness
  # (conftest fixtures, helpers, registered markers) belongs to the tests, so it
  # has to come from the PR too. Copying only test files left the base's
  # pytest.ini in place, and --strict-markers then rejected markers this branch
  # introduces ('regression', 'stress') — every run aborted during collection.
  # The base keeps app/, which is the old product code these tests must catch.
  # Support that needs product code the PR adds cannot load there, and one such conftest
  # stops every test under it: for those files the base's own version stands in. No test
  # is excused by that. Each runs, or its own module needs the code the base lacks.
  local stand_ins stand_in proved
  proved="$(_files_of "${new_regression_ids[@]}")"
  # shellcheck disable=SC2086 # deliberate word splitting: test paths hold no spaces
  stand_ins="$("$MAIN_PY" "$SCRIPT_DIR/verdict.py" regression-proof-base-support \
    --head-repo "$REPO_ROOT" --base-repo "$WT" $proved)"
  rm -rf "$WT/apps/api/tests"
  cp -R "$API_DIR/tests" "$WT/apps/api/tests"
  while IFS= read -r stand_in; do
    [ -n "$stand_in" ] || continue
    if git -C "$WT" cat-file -e "HEAD:apps/api/$stand_in" 2>/dev/null; then
      git -C "$WT" checkout -q HEAD -- "apps/api/$stand_in"
    elif [ "${stand_in##*/}" = conftest.py ]; then
      rm -f "$WT/apps/api/$stand_in"
    fi
  done <<< "$stand_ins"
  [ -z "$stand_ins" ] || echo "regression-proof: the base's own version stands in for $(wc -l <<< "$stand_ins" | tr -d ' ') test support file(s) that need code this PR adds"
  cp -f "$API_DIR/pytest.ini" "$WT/apps/api/pytest.ini"
  # Except offline_env.py: it is the environment the APP needs to boot (export_openapi and
  # alembic_offline import it too), so it has to match the base's Settings. A PR that
  # dropped a required setting otherwise fails every base run at conftest import.
  if git -C "$REPO_ROOT" cat-file -e "$BASE:apps/api/tests/offline_env.py" 2>/dev/null; then
    git -C "$REPO_ROOT" show "$BASE:apps/api/tests/offline_env.py" > "$WT/apps/api/tests/offline_env.py"
  fi

  lock_diff="$(git -C "$REPO_ROOT" diff --name-only "$BASE" HEAD -- uv.lock)"

  # Run from apps/api, the same working directory the real suite uses.
  cd "$WT/apps/api"
  # $WT/libs comes first so `shared.*` resolves to the BASE worktree too, not just
  # `app.*`.
  export ENV=development PYTHONPATH="$WT/libs:$WT/apps/api"

  if [ -n "$lock_diff" ]; then
    ci_group "uv.lock differs from base: sync the base revision's own venv"
    (cd "$WT" && uv sync --frozen --package gaia --group backend --group dev)
    ci_endgroup
    VENV_PY="$WT/.venv/bin/python"
  fi
  # Install Playwright Chromium on demand whenever a new regression test renders with Chromium,
  # so the integration slice skips the ~15s browser install on the 99% of runs without one.
  if bash "$SCRIPT_DIR/browser.sh" needs-playwright-chromium "${new_regression_ids[@]}"; then
    bash "$SCRIPT_DIR/browser.sh" install-playwright-chromium "$VENV_PY"
  fi

  # Only the services tier runs bridge/Node CLI tests; unit-tier (--services false)
  # lanes only have `only-nx` installed and would otherwise download all 3,000
  # workspace packages onto slow runner disk for pure Python unit tests.
  if [ "$SERVICES" != "false" ]; then
    regression_proof_install_node "$WT"
  fi

  local rc
  set +e
  regression_proof_run "$JUNIT" "$LOG" "${new_regression_ids[@]}"
  rc=$?
  set -e

  # Exit 5: verdict.py named marked tests that pytest's own `-m regression` then
  # did not collect. The two disagree, so nothing was proven.
  if [ "$rc" -eq 5 ]; then
    ci_verdict_die --lane "$LANE" --status fail \
      --summary "pytest collected none of the ${#new_regression_ids[@]} regression test(s) verdict.py selected" \
      --advice "The mark is on something pytest -m regression does not see; put it on the test, its class, pytestmark, or a pytest.param case."
  fi

  # Any other exit but 0/1 is a collection abort (2, or 4 for a conftest or a
  # node id whose module would not import): pytest ran nothing, so one head-only
  # import voided every test. Only then one start asks which modules import and one
  # more runs those. Where a conftest stops even that, each test file is run alone, so
  # the abort costs only the tests under it. The everything-imports path stays one start.
  local runs=(--run "$JUNIT" "$LOG") files=() importable=() file node_id listed
  if [ "$rc" -ne 0 ] && [ "$rc" -ne 1 ]; then
    while IFS= read -r file; do files+=("$file"); done <<< "$proved"
    set +e
    regression_proof_run "$RUNS/collected.xml" "$RUNS/collected.log" "${files[@]}" \
      --collect-only --continue-on-collection-errors
    set -e
    if [ -s "$RUNS/collected.xml" ]; then
      listed="$(uv run --no-project "$SCRIPT_DIR/verdict.py" regression-proof-importable \
        "$RUNS/collected.xml" "${new_regression_ids[@]}")"
      while IFS= read -r node_id; do [ -n "$node_id" ] && importable+=("$node_id"); done <<< "$listed"
    fi
  fi
  if [ -s "$RUNS/collected.xml" ] && [ "${#importable[@]}" -lt "${#new_regression_ids[@]}" ]; then
    echo "regression-proof: ${#importable[@]} of ${#new_regression_ids[@]} test(s) are in modules that import on base"
    runs=(--run "$RUNS/collected.xml" "$RUNS/collected.log")
    if [ "${#importable[@]}" -gt 0 ]; then
      set +e
      regression_proof_run "$JUNIT" "$LOG" "${importable[@]}"
      set -e
      runs+=(--run "$JUNIT" "$LOG")
    fi
  elif [ "$rc" -ne 0 ] && [ "$rc" -ne 1 ]; then
    local file_ids n=0
    echo "regression-proof: the base run could not collect (pytest exit $rc); running each of ${#files[@]} test file(s) alone"
    runs=()
    for file in "${files[@]}"; do
      file_ids=()
      for node_id in "${new_regression_ids[@]}"; do
        if [ "${node_id%%::*}" = "$file" ]; then file_ids+=("$node_id"); fi
      done
      n=$((n + 1))
      set +e
      regression_proof_run "$RUNS/$n.xml" "$RUNS/$n.log" "${file_ids[@]}"
      rc=$?
      set -e
      echo "  $file: pytest exit $rc"
      runs+=(--run "$RUNS/$n.xml" "$RUNS/$n.log")
    done
  elif [ ! -s "$JUNIT" ]; then
    # No report at all means pytest never ran (missing interpreter, unwritable
    # path). That is a failure, not a pass — an earlier version of this script
    # redirected into a directory absent on the runner, so pytest never executed
    # and every check below was skipped on the way to printing success.
    echo "       The check did not run; treating that as a failure, not a pass."
    tail -40 "$LOG"
    ci_verdict_die --lane "$LANE" --status error \
      --summary "pytest wrote no JUnit report (exit $rc) — the check did not run" \
      --advice "That is a failure, not a pass: an earlier version of this script redirected into a directory absent on the runner and printed success."
  fi

  # The verdict is per-test and structural (JUnit), not a count scraped from the
  # summary line: a run can be "0 passed" while proving nothing, because a test
  # that ERRORS never reached its assertions. See `verdict.py regression-proof-verdict`,
  # which also writes this lane's verdict — one finding per test that did not go
  # red on base, at the test's own file and line, and one per conftest or module
  # that cannot import on base, read from the run's report or its output. Paths in
  # the JUnit are relative to apps/api, hence --path-prefix.
  if ! uv run --no-project "$SCRIPT_DIR/verdict.py" regression-proof-verdict "${runs[@]}" \
    --base-root "$WT/apps/api" --head-repo "$REPO_ROOT" --base-repo "$WT" --lane "$LANE" --path-prefix apps/api/; then
    echo "--- pytest output (base revision) ---"
    tail -40 "$LOG"
    exit 1
  fi
}

# Give the base worktree its own node_modules when this lane's checkout has one.
# The bridge e2e drives packages/cli through tsx, and a bare worktree has none, so
# its CLI fixture ERRORED before the assertion (run 45456295720). The base's own
# lockfile is installed, from the store the checkout used, so the CLI and the
# @gaia/shared it links are the base's product code — the JS twin of PYTHONPATH.
regression_proof_install_node() {
  local wt="$1" modules="$REPO_ROOT/node_modules/.modules.yaml" store log
  [ -f "$modules" ] || return 0
  store="$(sed -n 's/^storeDir: *//p' "$modules")"
  log="$(mktemp)"
  echo "regression-proof: installing the base revision's node_modules (store $store)"
  if ! ELECTRON_SKIP_BINARY_DOWNLOAD=1 pnpm --dir "$wt" install --frozen-lockfile --prefer-offline \
    --store-dir "$store" > "$log" 2>&1; then
    tail -40 "$log"
    ci_verdict_die --lane "$LANE" --status error \
      --summary "pnpm install failed in the base worktree — the base revision's JS could not run" \
      --advice "The log above is pnpm's; the base lockfile must install from the checkout's store."
  fi
  rm -f "$log"
}

# One base-revision pytest run over the given node ids: report to $1, output to $2.
# -W ignore::DeprecationWarning: this lane runs the BRANCH's pytest.ini
# (filterwarnings included) against the BASE's product code. Base code
# legitimately predates this branch's deprecation fixes (e.g. the
# mcp_use.exceptions import fixed on this branch), so warning-as-error here
# measures base deprecations, not whether the pinned bug exists. The
# warnings policy's job is policing the branch's code — that happens in the
# main test-python run. This lane's job is assertion-level proof on base.
# PY_COLORS=0: the verdict reads the error line out of this output and the
# report, and an inherited FORCE_COLOR wraps both in escape codes; pytest lets
# PY_COLORS override FORCE_COLOR and --color alike.
regression_proof_run() {
  local junit="$1" log="$2"
  shift 2
  PY_COLORS=0 "$VENV_PY" -m pytest "$@" -m regression -q --tb=no --no-header \
    -p no:cacheprovider -o addopts="--strict-markers" -W ignore::DeprecationWarning \
    --junitxml="$junit" > "$log" 2>&1
}

usage() {
  sed -n '2,30p' "$0" >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    timings)          cmd_timings "$@" ;;
    slices)           cmd_slices "$@" ;;
    slice)            cmd_slice "$@" ;;
    files)            cmd_files "$@" ;;
    shared-suite)     cmd_shared_suite "$@" ;;
    contract-fuzz)    cmd_contract_fuzz "$@" ;;
    flake-gate)       cmd_flake_gate "$@" ;;
    regression-proof) cmd_regression_proof "$@" ;;
    *)
      echo "pytest.sh: unknown subcommand '${sub}'" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
