#!/usr/bin/env bash
set -euo pipefail

# Verify every Grafana alert rule the way CI does, in one command:
#
#   1. extract the Grafana A/B/C rules into Prometheus-native YAML, enforcing
#      that every rule has a promtool test file (--test-dir)
#   2. lint the extracted rules with pint (offline checks)
#   3. validate the extracted rule file with promtool check rules
#   4. prove every rule fires and stays quiet with promtool test rules
#   5. prove every metric a rule queries is registered and recorded by
#      production code, or is a listed exporter series
#
# The tool versions are tools/alert-rules/tool-versions.env, what production
# runs. CI runs this script with the pinned binaries installed; elsewhere it
# runs the same versions' images, so it works on a machine without them.
#
# Usage:
#   tools/alert-rules/verify.sh [--rules-only]
#
# --rules-only skips step 5 (covered separately by alert-rules:metric-contract in CI
# so backend/bot PRs that do not touch alert YAML run only the 9 s metric contract).

RULES_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --rules-only) RULES_ONLY=1 ;;
    *) echo "usage: tools/alert-rules/verify.sh [--rules-only]" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

# shellcheck source=tools/alert-rules/tool-versions.env
source tools/alert-rules/tool-versions.env

# The binary on PATH when there is one (CI installs the pinned release with
# `scripts/ci/audit.sh alert-rule-tools`), else the same version's image.
run_tool() {
  local tool="$1"
  shift
  if type -P "$tool" >/dev/null; then
    "$tool" "$@"
    return
  fi
  if ! command -v docker >/dev/null 2>&1; then
    echo "error: $tool is not on PATH and docker is not available to run its image" >&2
    exit 1
  fi
  case "$tool" in
    pint) docker run --rm -v "$PWD:/work" -w /work "ghcr.io/cloudflare/pint:$PINT_VERSION" pint "$@" ;;
    promtool) docker run --rm --entrypoint promtool -v "$PWD:/work" -w /work "prom/prometheus:v$PROMETHEUS_VERSION" "$@" ;;
  esac
}

RULES="tools/alert-rules/gaia-rules.yaml"
TESTS="tools/alert-rules/tests"

# --test-dir makes the extractor fail if any rule has no test file (or any test
# file has no rule), so a rule that "provisions cleanly and never fires" can no
# longer ship quietly. --no-build forbids building sdist deps from source (the
# pinned pyyaml wheel is all this script needs).
uv run --no-build tools/alert-rules/extract_promql.py -o "$RULES" --test-dir "$TESTS"
echo "extracted + coverage-checked -> $RULES"

echo "==> pint (offline checks)"
run_tool pint --no-color --offline --config config/pint.hcl lint "$RULES"

echo "==> promtool check rules"
run_tool promtool check rules "$RULES"

echo "==> promtool test rules"
# rule_files inside each test is relative to the test file, so paths stay repo-relative.
test_files=("$TESTS"/*.yaml)
# Batch files per worker so promtool starts ~8 times instead of once per test file.
export -f run_tool
export PINT_VERSION PROMETHEUS_VERSION
printf '%s\0' "${test_files[@]}" | xargs -0 -n 10 -P "$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN)" bash -c '
  status=0
  out=$(run_tool promtool test rules "$@" 2>&1) || status=1
  printf "%s\n" "$out"
  exit "$status"
' _

if ((RULES_ONLY == 0)); then
  echo "==> metric contract"
  uv run --frozen --no-build --isolated --only-group harness python3 tools/lints/check_alert_metric_contract.py
fi

echo "OK: all ${#test_files[@]} alert-rule test files pass"
