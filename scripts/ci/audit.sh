#!/usr/bin/env bash
# audit.sh — the standing checks on what we depend on and what we emit.
#
# Subcommands:
#   pnpm               Fail-loud `pnpm audit` gate for the JS workspace, with
#                      an allowlist that requires an owner, a reason and an
#                      expiry (an expired entry fails).
#   pip                Fail-loud `pip-audit` gate over every package in uv.lock.
#   playwright-pin     apps/api/Dockerfile's PLAYWRIGHT_VERSION must equal the
#                      playwright version in uv.lock.
#   model-pin          apps/api/Dockerfile's baked EMBEDDING_MODEL/RERANKER_MODEL
#                      must equal the model names in app/constants/memory.py.
#   alert-rule-tools   Install pinned pint + promtool for the alert-rules lane
#                      into $RUNNER_TEMP/bin and prepend it to $GITHUB_PATH.
#   db-tools           Install squawk + tbls for lint-python's schema gates, at the versions
#                      mise.toml [tools] pins and each build's pinned sha256, into
#                      $RUNNER_TEMP/bin and prepend it to $GITHUB_PATH.
#   ratchet            Install ratchet for lint-node's guidance-lint, at the version
#                      mise.toml [tools] pins and that build's pinned sha256, into
#                      $RUNNER_TEMP/bin and prepend it to $GITHUB_PATH.
#   evlog              Per-file observability ratchet over the changed Python
#                      files: a file whose score dropped fails the lane.
#   uv-lock            Every tracked uv.lock must still resolve from its
#                      pyproject.toml (`uv lock --check`), standalone projects
#                      outside the root workspace included.
#   secrets --lane L   Pinned gitleaks over every commit this change adds,
#                      merged-in branches included: base-rev..HEAD on a PR and
#                      a merge group, the pushed range on a push.
#   semgrep --lane L   The pinned semgrep image over apps/api/app with the vendored
#                      rule pack, CI's and local's one command; fails on a
#                      finding and on a scan that saw zero files.
#   trivy              The pinned trivy image over the tracked tree: CRITICAL and
#                      HIGH vulnerabilities and secrets, less .trivyignore.yaml's
#                      exceptions. The scan job's and `mise ci:local --only trivy`'s
#                      one command, so its version and settings live only here.
#
# Both audits fail on every advisory at or above their level, on a PR as on
# master, as trivy does: a CVE in what master already ships blocks the next
# change until the package is bumped or the advisory is allowlisted with a
# reason. Dependabot security updates open the bump.
#
# Env contract:
#   pnpm              PNPM_AUDIT_LEVEL (high),
#                     PNPM_AUDIT_ALLOWLIST (config/pnpm-audit-allowlist.json),
#                     PNPM_AUDIT_TODAY (tests), PNPM_AUDIT_ROOT (tests).
#                     Exit: 0 clean / all allowlisted; 1 findings or expired
#                     entries; 2 the audit itself could not run.
#   pip               PIP_AUDIT_ALLOWLIST (config/pip-audit-allowlist.json),
#                     PIP_AUDIT_TODAY (tests), PIP_AUDIT_ROOT (tests), RUNNER_TEMP.
#                     Exit codes as pnpm's.
#   playwright-pin    none.
#   model-pin         none.
#   alert-rule-tools  RUNNER_TEMP (required), GITHUB_PATH.
#   db-tools          RUNNER_TEMP (required), GITHUB_PATH; DB_TOOLS_MISE (tests;
#                     defaults to the repo's mise.toml). Exit: 0 installed; 1 a
#                     version or platform with no pinned sha256, or a bad download.
#   ratchet           RUNNER_TEMP, GITHUB_PATH (both required); RATCHET_RELEASE_URL
#                     and RATCHET_SHA256 (tests). Exit as db-tools'.
#   evlog             GAIA_PR_BASE or GITHUB_BASE_REF (optional; falls back to
#                     NX_BASE/master locally), RUNNER_TEMP; needs a fetch-depth: 0
#                     checkout.
#   uv-lock           UV_LOCK_ROOT (tests; defaults to the repo root). Needs uv
#                     and index access. Exit: 0 all current; 1 any stale lock.
#   secrets           GAIA_PR_BASE (PR, merge group) or PUSH_BEFORE_SHA (push),
#                     GITLEAKS_CACHE (the release tarball's cache dir), RUNNER_TEMP;
#                     GITLEAKS_RELEASE_URL / GITLEAKS_SHA256 replace the pin
#                     only for the script's own tests;
#                     SECRETS_ROOT (tests; defaults to the repo root);
#                     needs a fetch-depth: 0 checkout. Exit: 0 clean; 1 a
#                     finding (its verdict written from the SARIF) or a failed scan.
#   semgrep           SEMGREP_ROOT (tests; defaults to the repo root), RUNNER_TEMP;
#                     needs docker. Exit: 0 clean; 1 a finding (its verdict written
#                     from the SARIF), zero files scanned, or a failed scan.
#   trivy             TRIVY_ROOT (tests; defaults to the repo root), TRIVY_CACHE_DIR
#                     (the vuln DB; defaults to ~/.cache/gaia-trivy), RUNNER_TEMP;
#                     needs docker. Exit: 0 clean; 1 a finding or a failed scan.
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"
# shellcheck source=scripts/ci/lib/pinned-release.sh
source "$(dirname "$0")/lib/pinned-release.sh"
# shellcheck source=scripts/ci/lib/service-images.sh
source "$(dirname "$0")/lib/service-images.sh"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

cmd_pnpm() {

  ROOT="${PNPM_AUDIT_ROOT:-$REPO_ROOT}"
  ALLOWLIST="${PNPM_AUDIT_ALLOWLIST:-$ROOT/config/pnpm-audit-allowlist.json}"
  LEVEL="${PNPM_AUDIT_LEVEL:-high}"
  TODAY="${PNPM_AUDIT_TODAY:-$(date -u +%Y-%m-%d)}"

  if [ ! -f "$ALLOWLIST" ]; then
    echo "::error::audit pnpm: allowlist not found at $ALLOWLIST" >&2
    exit 2
  fi

  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT

  # --prod: only dependencies/optionalDependencies reach a build or a runtime,
  # devDependencies are gated separately by Dependabot. pnpm exits non-zero
  # whenever it found anything, so do not let that abort the script here.
  set +e
  pnpm --dir "$ROOT" audit --prod --json >"$tmp/audit.json" 2>"$tmp/audit.err"
  pnpm_exit=$?
  set -e

  AUDIT_JSON="$tmp/audit.json" AUDIT_ERR="$tmp/audit.err" PNPM_EXIT="$pnpm_exit" \
  ALLOWLIST="$ALLOWLIST" LEVEL="$LEVEL" TODAY="$TODAY" node - <<'NODE'
const fs = require("node:fs");
const { AUDIT_JSON, AUDIT_ERR, PNPM_EXIT, ALLOWLIST, LEVEL, TODAY } = process.env;
const RANK = { low: 0, moderate: 1, high: 2, critical: 3 };
const fail = (msg, code) => { console.error(`::error::pnpm-audit: ${msg}`); process.exit(code); };

if (!(LEVEL in RANK)) fail(`PNPM_AUDIT_LEVEL must be one of ${Object.keys(RANK).join("|")}, got "${LEVEL}"`, 2);
if (!/^\d{4}-\d{2}-\d{2}$/.test(TODAY)) fail(`bad date "${TODAY}"`, 2);

let report;
try {
  report = JSON.parse(fs.readFileSync(AUDIT_JSON, "utf8"));
  if (!report || typeof report.advisories !== "object") throw new Error("no advisories field");
} catch (e) {
  const err = fs.readFileSync(AUDIT_ERR, "utf8").trim();
  fail(`pnpm audit produced no usable report (exit ${PNPM_EXIT}): ${e.message}\n${err}`, 2);
}

let allow;
try {
  allow = JSON.parse(fs.readFileSync(ALLOWLIST, "utf8")).allow;
  if (!Array.isArray(allow)) throw new Error('"allow" must be an array');
  for (const e of allow) {
    if (!/^(CVE-\d{4}-\d{4,}|GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4})$/.test(e.id || "")) throw new Error(`bad id ${JSON.stringify(e.id)}`);
    if (!e.reason || typeof e.reason !== "string") throw new Error(`${e.id}: reason is required`);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(e.expires || "")) throw new Error(`${e.id}: expires must be YYYY-MM-DD`);
  }
} catch (e) {
  fail(`malformed allowlist ${ALLOWLIST}: ${e.message}`, 2);
}

const expired = allow.filter((e) => e.expires < TODAY);
const active = new Map(allow.filter((e) => e.expires >= TODAY).map((e) => [e.id, e]));
const used = new Set();

const bySeverity = { low: 0, moderate: 0, high: 0, critical: 0 };
const failing = [];
const suppressed = [];
for (const a of Object.values(report.advisories)) {
  bySeverity[a.severity] = (bySeverity[a.severity] || 0) + 1;
  if ((RANK[a.severity] ?? -1) < RANK[LEVEL]) continue;
  const ids = [a.github_advisory_id, ...(a.cves || [])].filter(Boolean);
  const hit = ids.map((id) => active.get(id)).find(Boolean);
  const row = {
    id: a.github_advisory_id,
    cves: a.cves || [],
    module: a.module_name,
    severity: a.severity,
    vulnerable_versions: a.vulnerable_versions,
    patched_versions: a.patched_versions,
    url: a.url,
    paths: (a.findings || []).flatMap((f) => f.paths || []).slice(0, 3),
  };
  if (hit) { used.add(hit.id); suppressed.push({ ...row, allowlisted_by: hit.id, reason: hit.reason, expires: hit.expires }); }
  else failing.push(row);
}
const unused = [...active.keys()].filter((id) => !used.has(id));

console.log(JSON.stringify({
  level: LEVEL, today: TODAY,
  advisories: Object.keys(report.advisories).length, by_severity: bySeverity,
  failing: failing.length, suppressed: suppressed.length,
  expired: expired.length, unused_allowlist: unused,
  details: { failing, suppressed, expired },
}, null, 2));

for (const e of expired) console.error(`::error::pnpm-audit: allowlist entry ${e.id} expired on ${e.expires} (${e.reason})`);
for (const f of failing) console.error(`::error::pnpm-audit: ${f.severity} ${f.module} ${f.id} ${f.cves.join(",")} ${f.url}`);
for (const id of unused) console.warn(`::warning::pnpm-audit: allowlist entry ${id} no longer matches any advisory; remove it`);

// exitCode, never exit(): stdout to a pipe is async on macOS, and exit() cuts the summary off.
if (failing.length || expired.length) process.exitCode = 1;
else console.log(`pnpm-audit: OK (${suppressed.length} allowlisted, threshold ${LEVEL})`);
NODE
}

cmd_pip() {

  local ROOT ignore=() pip_exit
  ROOT="${PIP_AUDIT_ROOT:-$REPO_ROOT}"
  # $RUNNER_TEMP, not /tmp: twenty runner instances share the box's /tmp, and
  # two jobs from different PRs would audit each other's export.
  tmp="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/pip-audit.XXXXXX")"
  trap 'rm -rf "$tmp"' EXIT

  # Every package uv.lock resolves, so no image's group (the api's backend) goes unaudited.
  (cd "$ROOT" && uv export --frozen --all-packages --all-groups --no-emit-workspace -o "$tmp/requirements.txt" > /dev/null)
  # Every allowlist id still in date becomes --ignore-vuln; an expired one fails the lane here.
  local allowed
  allowed="$(ALLOWLIST="${PIP_AUDIT_ALLOWLIST:-$REPO_ROOT/config/pip-audit-allowlist.json}" \
    TODAY="${PIP_AUDIT_TODAY:-$(date -u +%Y-%m-%d)}" python3 - <<'PY'
from __future__ import annotations

from datetime import date
import json
import os
import sys


def calendar_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if len(text) == 10 else None
    except ValueError:
        return None


today = date.fromisoformat(os.environ["TODAY"])
entries = json.loads(open(os.environ["ALLOWLIST"]).read())["allow"]
expired = False
for entry in entries:
    expires = calendar_date(entry.get("expires", ""))
    if not entry.get("reason") or expires is None:
        print(f"::error::pip-audit: allowlist entry {entry.get('id')} needs a reason and expires (YYYY-MM-DD)", file=sys.stderr)
        expired = True
    elif expires < today:
        print(f"::error::pip-audit: allowlist entry {entry['id']} expired on {entry['expires']} ({entry['reason']})", file=sys.stderr)
        expired = True
    else:
        print(entry["id"])
sys.exit(1 if expired else 0)
PY
  )" || return 1
  for id in $allowed; do ignore+=(--ignore-vuln "$id"); done
  # pip-audit exits 1 whenever it found anything; the verdict is decided below.
  set +e
  uv run --frozen --no-build --isolated --only-group lint pip-audit --strict --skip-editable --disable-pip ${ignore[@]+"${ignore[@]}"} \
    -r "$tmp/requirements.txt" -f json -o "$tmp/audit.json" 2> "$tmp/audit.err"
  pip_exit=$?
  set -e

  AUDIT_JSON="$tmp/audit.json" AUDIT_ERR="$tmp/audit.err" PIP_EXIT="$pip_exit" \
  python3 - <<'PY'
import json
import os
import sys
from pathlib import Path


def fail(message: str, code: int) -> None:
    print(f"::error::pip-audit: {message}", file=sys.stderr)
    raise SystemExit(code)


report_path = Path(os.environ["AUDIT_JSON"])
err = Path(os.environ["AUDIT_ERR"]).read_text().strip()
try:
    dependencies = json.loads(report_path.read_text())["dependencies"]
except (OSError, ValueError, KeyError) as exc:
    fail(f"pip-audit produced no usable report (exit {os.environ['PIP_EXIT']}): {exc}\n{err}", 2)

failing = [
    f"{dep['name']} {dep['version']} {vuln['id']} (fix: {', '.join(vuln.get('fix_versions') or []) or 'none'})"
    for dep in dependencies
    for vuln in dep.get("vulns", [])
]
for row in failing:
    print(f"::error::pip-audit: {row}")
if failing:
    print(f"pip-audit: {len(failing)} advisory(ies) to fix")
    raise SystemExit(1)
if os.environ["PIP_EXIT"] != "0":
    # --strict failures (a dependency it could not audit) leave no vulns at all.
    fail(f"pip-audit exited {os.environ['PIP_EXIT']} with no advisory to show for it:\n{err}", 2)
print("pip-audit: OK (no advisory outside config/pip-audit-allowlist.json)")
PY
}

cmd_playwright_pin() {
  DOCKERFILE="$REPO_ROOT/apps/api/Dockerfile"

  fail=0
  check() {
    local pkg="$1" arg="$2" lock docker
    lock="$(awk -v n="name = \"$pkg\"" '$0==n{f=1} f && /^version = /{gsub(/"/,"",$3); print $3; exit}' "$REPO_ROOT/uv.lock")"
    docker="$(sed -nE "s/^ARG $arg=(.*)\$/\1/p" "$DOCKERFILE" | head -1)"
    if [ -z "$lock" ] || [ -z "$docker" ]; then
      echo "::error::could not read $pkg version (uv.lock='$lock', Dockerfile ARG $arg='$docker')"; fail=1; return
    fi
    if [ "$lock" != "$docker" ]; then
      echo "::error::$pkg pin drift: uv.lock has $lock, apps/api/Dockerfile ARG $arg=$docker"
      echo "Update the ARG so the browsers stage downloads the revision the runtime library expects."
      fail=1; return
    fi
    echo "$pkg pin OK ($lock)"
  }

  check playwright PLAYWRIGHT_VERSION
  exit "$fail"
}

cmd_model_pin() {
  DOCKERFILE="$REPO_ROOT/apps/api/Dockerfile"
  CONSTANTS="$REPO_ROOT/apps/api/app/constants/memory.py"

  fail=0
  check() {
    local constant="$1" arg="$2" code docker
    code="$(grep -E "^$constant = |^ +name=os.getenv\(\"GAIA_EMBEDDING_MODEL\"" "$CONSTANTS" | grep -oE '"[^"]+"' | tail -1 | tr -d '"')"
    docker="$(sed -nE "s/^ARG $arg=(.*)\$/\1/p" "$DOCKERFILE" | head -1)"
    if [ -z "$code" ] || [ -z "$docker" ]; then
      echo "::error::could not read $constant (memory.py='$code', Dockerfile ARG $arg='$docker')"; fail=1; return
    fi
    if [ "$code" != "$docker" ]; then
      echo "::error::baked model drift: $constant is $code, apps/api/Dockerfile ARG $arg=$docker"
      echo "Update the ARG and its revision so the image bakes the model the runtime loads."
      fail=1; return
    fi
    echo "$constant baked OK ($code)"
  }

  check LOCAL_EMBEDDING_MODEL EMBEDDING_MODEL
  check RERANKER_MODEL_NAME RERANKER_MODEL
  check RERANKER_MODEL_REVISION RERANKER_MODEL_REVISION
  exit "$fail"
}

cmd_alert_rule_tools() {

  # shellcheck source=tools/alert-rules/tool-versions.env
  source "$(dirname "$0")/../../tools/alert-rules/tool-versions.env"

  BIN="${RUNNER_TEMP:?RUNNER_TEMP is required}/bin"
  WORK="$(mktemp -d "${RUNNER_TEMP}/alert-rule-tools.XXXXXX")"
  mkdir -p "$BIN"

  echo "::group::install"
  fetch_verified "pint $PINT_VERSION" \
    "https://github.com/cloudflare/pint/releases/download/v${PINT_VERSION}/pint-${PINT_VERSION}-linux-amd64.tar.gz" \
    sha256 "$PINT_SHA256" "$WORK/pint.tar.gz"
  tar -xzf "$WORK/pint.tar.gz" -C "$WORK"
  install -m 0755 "$WORK/pint-linux-amd64" "$BIN/pint"

  fetch_verified "prometheus $PROMETHEUS_VERSION" \
    "https://github.com/prometheus/prometheus/releases/download/v${PROMETHEUS_VERSION}/prometheus-${PROMETHEUS_VERSION}.linux-amd64.tar.gz" \
    sha256 "$PROMETHEUS_SHA256" "$WORK/prometheus.tar.gz"
  tar -xzf "$WORK/prometheus.tar.gz" -C "$WORK"
  install -m 0755 "$WORK/prometheus-${PROMETHEUS_VERSION}.linux-amd64/promtool" "$BIN/promtool"
  rm -rf "$WORK"
  echo "::endgroup::"

  echo "$BIN" >> "$GITHUB_PATH"
  echo "pint v${PINT_VERSION} + promtool v${PROMETHEUS_VERSION} installed in $BIN"
}

# The version mise.toml [tools] pins for a tool, so CI and `mise install` run one binary.
mise_tool_version() {
  python3 -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["tools"][sys.argv[2]])' \
    "${DB_TOOLS_MISE:-$REPO_ROOT/mise.toml}" "$1"
}

# A release build's sha256, pinned per version: a mise.toml bump without one here fails loud.
db_tool_sha256() {
  case "$1" in
    squawk-2.74.0-linux-x64) echo 62e2df12169cfdc77bb5f151261cdce419db9b72c49816d6fbcc421314bf1083 ;;
    squawk-2.74.0-linux-arm64) echo 89aacf30e03ab578b4c750a111fbfc9eb9077ea5a485b22cc5d8f8be03aa815d ;;
    tbls-1.97.0-linux-amd64) echo 43c81f408495d9b626d0265a6ebb57c6d1c4a5e072d3eecc3e88825cc6c64e9a ;;
    tbls-1.97.0-linux-arm64) echo 5fcb86bd466980785c96b41b3d3cf968ec8f6ebeb715511bb7c0b1eb992c0c31 ;;
    *) ci_die "db-tools: no pinned sha256 for $1; pin it here in the commit that bumps mise.toml" ;;
  esac
}

cmd_db_tools() {
  local bin work squawk_version tbls_version squawk_arch tbls_arch squawk_sha tbls_sha
  case "$(uname -m)" in
    x86_64 | amd64) squawk_arch=x64 tbls_arch=amd64 ;;
    aarch64 | arm64) squawk_arch=arm64 tbls_arch=arm64 ;;
    *) ci_die "db-tools: no squawk or tbls build for $(uname -m)" ;;
  esac
  squawk_version="$(mise_tool_version github:sbdchd/squawk)"
  tbls_version="$(mise_tool_version tbls)"
  squawk_sha="$(db_tool_sha256 "squawk-${squawk_version}-linux-${squawk_arch}")"
  tbls_sha="$(db_tool_sha256 "tbls-${tbls_version}-linux-${tbls_arch}")"
  [ "$(uname -s)" = Linux ] || ci_die "db-tools: installs Linux builds only; locally, mise install provides both"
  bin="${RUNNER_TEMP:?RUNNER_TEMP is required}/bin"
  work="$(mktemp -d "${RUNNER_TEMP}/db-tools.XXXXXX")"
  mkdir -p "$bin"

  fetch_verified "squawk $squawk_version" \
    "https://github.com/sbdchd/squawk/releases/download/v${squawk_version}/squawk-linux-${squawk_arch}" \
    sha256 "$squawk_sha" "$work/squawk"
  install -m 0755 "$work/squawk" "$bin/squawk"

  fetch_verified "tbls $tbls_version" \
    "https://github.com/k1LoW/tbls/releases/download/v${tbls_version}/tbls_v${tbls_version}_linux_${tbls_arch}.tar.gz" \
    sha256 "$tbls_sha" "$work/tbls.tar.gz"
  tar -xzf "$work/tbls.tar.gz" -C "$work" tbls
  install -m 0755 "$work/tbls" "$bin/tbls"
  rm -rf "$work"

  echo "$bin" >> "${GITHUB_PATH:?GITHUB_PATH is required}"
  ci_ok "squawk $squawk_version + tbls $tbls_version installed in $bin"
}

# The Linux release's sha256, pinned per version: a mise.toml bump without one here fails loud.
ratchet_sha256() {
  case "$1" in
    0.1.4-x86_64) echo b39f0b4fdbc4666da8f439330899095671246e89b428162d3c6a760ff983bf54 ;;
    0.1.4-aarch64) echo 164cf78850d42aa7621aa3d740b05878abbc16f7906f18914b4f828ecf9aec56 ;;
    *) ci_die "ratchet: no pinned sha256 for $1; pin it here in the commit that bumps mise.toml" ;;
  esac
}

cmd_ratchet() {
  local bin work version arch want url
  case "$(uname -m)" in
    x86_64 | amd64) arch=x86_64 ;;
    aarch64 | arm64) arch=aarch64 ;;
    *) ci_die "ratchet: no build for $(uname -m)" ;;
  esac
  version="$(mise_tool_version github:itsthecsguy/ratchet)"
  want="${RATCHET_SHA256:-$(ratchet_sha256 "${version}-${arch}")}"
  url="${RATCHET_RELEASE_URL:-https://github.com/itsthecsguy/ratchet/releases/download/v${version}/ratchet-v${version}-${arch}-unknown-linux-gnu.tar.gz}"
  bin="${RUNNER_TEMP:?RUNNER_TEMP is required}/bin"
  work="$(mktemp -d "${RUNNER_TEMP}/ratchet.XXXXXX")"
  mkdir -p "$bin"
  fetch_verified "ratchet $version" "$url" sha256 "$want" "$work/ratchet.tar.gz"
  tar -xzf "$work/ratchet.tar.gz" -C "$work" --strip-components 1
  install -m 0755 "$work/ratchet" "$bin/ratchet"
  rm -rf "$work"
  echo "$bin" >> "${GITHUB_PATH:?GITHUB_PATH is required}"
  ci_ok "ratchet $version installed in $bin"
}

cmd_evlog() {

  # changes.sh owns the base: a branch, a remote ref or a merge group's sha.
  BASE_SHA=$(git merge-base "$(bash "$REPO_ROOT/scripts/ci/changes.sh" base-rev)" HEAD)
  # Scratch lives under the job's own temp dir, never a fixed /tmp name: /tmp
  # is sticky and shared by every user on a self-hosted box, so a file left
  # behind by another runner user is unwritable (EACCES) for this one.
  WORK=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/evlog-ratchet.XXXXXX")
  # NB: keep the dir name free of sensitivity terms ("checkout",
  # "auth", ...) — it prefixes every base file path. Only the changed files are
  # written there: a whole worktree was 11 s to read a handful of them.
  BASE_DIR="$WORK/obs-merge-base"
  trap 'rm -rf "$WORK"' EXIT

  # Same merge-base diff + ACMR filter as `changes.sh files`, plus -M and
  # --name-status to see the old path of each rename.
  : > "$WORK"/head-files.txt
  : > "$WORK"/base-paths.txt
  : > "$WORK"/base-files.txt
  : > "$WORK"/renames.txt
  while IFS=$'\t' read -r status p1 p2; do
    case "$status" in
      R*)
        head_path="$p2"
        base_path="$p1"
        ;;
      *)
        head_path="$p1"
        base_path="$p1"
        ;;
    esac
    case "$head_path" in
      *.py) ;;
      *) continue ;;
    esac
    if [ -f "$head_path" ]; then
      echo "$head_path" >> "$WORK"/head-files.txt
    fi
    if [[ "$status" != A* ]]; then
      echo "$base_path" >> "$WORK"/base-paths.txt
      echo "$BASE_DIR/$base_path" >> "$WORK"/base-files.txt
      if [ "$base_path" != "$head_path" ]; then
        printf '%s\t%s\n' "$base_path" "$head_path" >> "$WORK"/renames.txt
      fi
    fi
  done < <(git diff --name-status -M --diff-filter=ACMR "$BASE_SHA"...HEAD)

  if [ ! -s "$WORK"/head-files.txt ]; then
    ci_ok "observability: OK (no changed Python files to ratchet)"
    return 0
  fi
  export GIT_INDEX_FILE="$WORK/base-index"
  git read-tree "$BASE_SHA"
  git checkout-index --prefix="$BASE_DIR/" --stdin < "$WORK"/base-paths.txt
  unset GIT_INDEX_FILE
  python3 tools/evlog_map --files-from "$WORK"/base-files.txt --json --no-write > "$WORK"/base-map.json
  python3 tools/evlog_map --files-from "$WORK"/head-files.txt --no-write \
    --baseline "$WORK"/base-map.json --rename-map "$WORK"/renames.txt
}

cmd_uv_lock() {
  local root="${UV_LOCK_ROOT:-$REPO_ROOT}" locks dir checked=0
  local stale=()
  locks=$(git -C "$root" ls-files -- ':(glob)**/uv.lock')
  [ -n "$locks" ] || ci_die "uv-lock: no tracked uv.lock under $root"

  while read -r lock; do
    dir=$(dirname "$lock")
    ci_group "uv lock --check ($dir)"
    if ! uv lock --check --project "$root/$dir"; then
      stale+=("$dir")
    fi
    ci_endgroup
    checked=$((checked + 1))
  done <<< "$locks"

  if [ "${#stale[@]}" -gt 0 ]; then
    ci_die "uv-lock: ${stale[*]}: uv.lock no longer resolves from pyproject.toml; run 'uv lock' there"
  fi
  ci_ok "uv-lock: OK ($checked lockfiles current)"
}

# The gitleaks CLI the secrets check runs, by its release tarball's sha256.
GITLEAKS_VERSION=8.24.3
gitleaks_sha256() {
  case "$1" in
    linux_x64) echo 9991e0b2903da4c8f6122b5c3186448b927a5da4deef1fe45271c3793f4ee29c ;;
    linux_arm64) echo 5f2edbe1f49f7b920f9e06e90759947d3c5dfc16f752fb93aaafc17e9d14cf07 ;;
    darwin_x64) echo 41c44ae8ad1d6eef57d4526ad0fd67d8129eee9a856f55c2b3b9395fd3d9ec0f ;;
    darwin_arm64) echo b90f13bb8c90ab72083d9b0c842e39dafb82c0e5c3f872f407366b7a58909013 ;;
    *) ci_die "secrets: gitleaks $GITLEAKS_VERSION has no pinned build for $1" ;;
  esac
}

# Extract the pinned gitleaks into <dir>. Only the release tarball is cached, and it is
# checked against its pin on every run: the box's cache outlives the job that wrote it.
install_gitleaks() {
  local dir="$1" os arch want url cache tarball
  case "$(uname -s)" in
    Linux) os=linux ;;
    Darwin) os=darwin ;;
    *) ci_die "secrets: no gitleaks build for $(uname -s)" ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) arch=x64 ;;
    aarch64 | arm64) arch=arm64 ;;
    *) ci_die "secrets: no gitleaks build for $(uname -m)" ;;
  esac
  want="${GITLEAKS_SHA256:-$(gitleaks_sha256 "${os}_${arch}")}"
  url="${GITLEAKS_RELEASE_URL:-https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_${os}_${arch}.tar.gz}"
  cache="${GITLEAKS_CACHE:-${RUNNER_TOOL_CACHE:-$HOME/.cache}/gitleaks}"
  tarball="$cache/gitleaks_${GITLEAKS_VERSION}_${os}_${arch}.tar.gz"
  if ! { [ -f "$tarball" ] && digest_matches sha256 "$want" "$tarball"; }; then
    mkdir -p "$cache"
    fetch_verified "gitleaks $GITLEAKS_VERSION (${os}_${arch})" "$url" sha256 "$want" "$dir/gitleaks.tar.gz"
    mv -f "$dir/gitleaks.tar.gz" "$tarball"
  fi
  tar -xzf "$tarball" -C "$dir" gitleaks
}

# Every commit the change adds, merged-in branches included: no --first-parent,
# which hid a fixture key a merged branch brought into #1723 until the master push.
secrets_range() {
  local root="$1" base
  if [[ "${CI_EVENT:-${GITHUB_EVENT_NAME:-}}" == "push" ]]; then
    base="${PUSH_BEFORE_SHA:-}"
    [[ "$base" =~ ^[0-9a-f]{40}$ && "$base" != "0000000000000000000000000000000000000000" ]] \
      || ci_die "secrets: a push needs PUSH_BEFORE_SHA, the commit the push moved from (got '${base}')"
  else
    base="$(cd "$root" && bash "$REPO_ROOT/scripts/ci/changes.sh" base-rev)"
  fi
  echo "${base}..HEAD"
}

cmd_secrets() {
  local lane=""
  if [[ "${1:-}" == "--lane" ]]; then
    lane="${2:?secrets --lane needs a lane id}"
  fi
  [ -n "$lane" ] || ci_die "secrets: --lane <job>/<check> is required"

  local root="${SECRETS_ROOT:-$REPO_ROOT}" range commits work sarif status=0
  range="$(secrets_range "$root")"
  commits="$(git -C "$root" rev-list --count "$range")"
  work="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/gitleaks.XXXXXX")"
  # shellcheck disable=SC2064 # expand now: work is local to this function
  trap "rm -rf '$work'" EXIT
  sarif="$work/gitleaks.sarif"
  install_gitleaks "$work"

  ci_group "gitleaks $GITLEAKS_VERSION over $range ($commits commits)"
  "$work/gitleaks" detect --source "$root" --config "$root/.gitleaks.toml" \
    --gitleaks-ignore-path "$root/.gitleaksignore" --log-opts="$range" \
    --redact --verbose --no-banner --exit-code=2 \
    --report-format=sarif --report-path="$sarif" || status=$?
  ci_endgroup

  case "$status" in
    0) ci_ok "gitleaks: OK ($commits commits in $range clean)" ;;
    2)
      python3 "$REPO_ROOT/scripts/ci/verdict.py" sarif --lane "$lane" "$sarif"
      ci_die "gitleaks: secrets found in $range (findings above); allowlist a fixture by exact value in .gitleaks.toml"
      ;;
    *) ci_die "gitleaks: the scan itself failed (exit $status)" ;;
  esac
}

# The scan CI gates on: the vendored rule pack over the API's Python, with the engine
# SEMGREP_IMAGE pins. The image has no ENTRYPOINT, so the command spells `semgrep`.
SEMGREP_RULES=tools/semgrep/p-python.yaml
SEMGREP_TARGET=apps/api/app

# A whole-directory scan, not diff-scoped: a security check that only looks at
# touched files stops noticing the rest. Semgrep scans the files git tracks, so
# the checkout and its git dir are mounted at their own paths: a worktree's .git
# is a file naming the main repo's git dir, and without it git lists nothing and
# semgrep passes over zero files. Zero files scanned is therefore a failure.
cmd_semgrep() {
  local lane=""
  if [[ "${1:-}" == "--lane" ]]; then
    lane="${2:?semgrep --lane needs a lane id}"
  fi
  [ -n "$lane" ] || ci_die "semgrep: --lane <job>/<check> is required"
  command -v docker >/dev/null || ci_die "semgrep: docker is not installed; it runs the pinned image $SEMGREP_IMAGE"

  local root="${SEMGREP_ROOT:-$REPO_ROOT}" common work container status=0 scanned report
  root="$(git -C "$root" rev-parse --show-toplevel)"
  common="$(git -C "$root" rev-parse --path-format=absolute --git-common-dir)"
  work="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/semgrep.XXXXXX")"
  local mounts=(-v "$root:$root:ro")
  [[ "$common" == "$root"/* ]] || mounts+=(-v "$common:$common:ro")

  # The container writes nothing to the host: its user maps to a different host uid
  # under rootless docker (the box), so the reports stay inside it and `docker cp`
  # brings them out owned by whoever runs this.
  container="$(docker create "${mounts[@]}" -w "$root" -e HOME=/tmp \
    -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0="$root" \
    "$SEMGREP_IMAGE" semgrep scan --config "$SEMGREP_RULES" "$SEMGREP_TARGET" \
    --error --metrics=off --sarif-output=/tmp/semgrep.sarif --json-output=/tmp/semgrep.json)"
  # shellcheck disable=SC2064 # expand now: work and container are local to this function
  trap "rm -rf '$work'; docker rm -f '$container' >/dev/null" EXIT

  ci_group "semgrep ($SEMGREP_RULES over $SEMGREP_TARGET)"
  docker start -a "$container" || status=$?
  ci_endgroup
  # A scan that died before writing a report leaves nothing to copy; the check below says so.
  for report in semgrep.json semgrep.sarif; do
    docker cp "$container:/tmp/$report" "$work/$report" || true
  done

  [ -f "$work/semgrep.json" ] || ci_die "semgrep: the scan itself failed (exit $status, no report written)"
  scanned="$(python3 -c 'import json, sys; print(len(json.load(open(sys.argv[1]))["paths"]["scanned"]))' "$work/semgrep.json")"
  [ "$scanned" -gt 0 ] || ci_die "semgrep: scanned 0 files under $SEMGREP_TARGET, so it checked nothing; git could not list the tree"
  case "$status" in
    0) ci_ok "semgrep: OK ($scanned files clean)" ;;
    1)
      python3 "$REPO_ROOT/scripts/ci/verdict.py" sarif --lane "$lane" "$work/semgrep.sarif"
      ci_die "semgrep: findings in $SEMGREP_TARGET (above)"
      ;;
    *) ci_die "semgrep: the scan itself failed (exit $status)" ;;
  esac
}

# trivy exits this on a finding, so a scan that could not run (exit 1) reads differently.
TRIVY_FINDINGS_EXIT=3

# The scan the queue's scan job gates on. Only tracked files are scanned, as they are on
# disk: CI's checkouts hold no untracked .env, node_modules or .venv, so neither does this.
cmd_trivy() {
  command -v docker >/dev/null || ci_die "trivy: docker is not installed; it runs the pinned image $TRIVY_IMAGE"
  local root="${TRIVY_ROOT:-$REPO_ROOT}" cache="${TRIVY_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/gaia-trivy}"
  local work status=0
  work="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/trivy.XXXXXX")"
  # shellcheck disable=SC2064 # expand now: work is local to this function
  trap "rm -rf '$work'" EXIT
  mkdir -p "$work/src" "$cache"
  # A tracked file deleted on disk has nothing to copy.
  (cd "$root" && git ls-files -z | while IFS= read -r -d '' file; do
    [ -e "$file" ] && printf '%s\0' "$file"
  done | tar --null -T - -cf -) | tar -xf - -C "$work/src"

  ci_group "trivy fs, CRITICAL and HIGH, over the tracked tree"
  docker run --rm -v "$work/src:/src:ro" -v "$cache:/cache" "$TRIVY_IMAGE" \
    fs --cache-dir /cache --skip-version-check --severity CRITICAL,HIGH --ignore-unfixed=false \
    --ignorefile /src/.trivyignore.yaml --exit-code "$TRIVY_FINDINGS_EXIT" --format table /src \
    2> "$work/stderr" || status=$?
  cat "$work/stderr" >&2
  ci_endgroup
  # trivy only warns when it cannot read a lockfile, then reports the rest of the tree clean.
  if grep -i "failed to parse" "$work/stderr" >&2; then
    ci_die "trivy: it could not read the lockfile above, so nothing in it was scanned; bump TRIVY_IMAGE in scripts/ci/lib/service-images.sh to a release that reads it"
  fi
  case "$status" in
    0) ci_ok "trivy: OK (no CRITICAL or HIGH finding outside .trivyignore.yaml)" ;;
    "$TRIVY_FINDINGS_EXIT") ci_die "trivy: findings (above); bump the package, or add a reasoned, expiring entry to .trivyignore.yaml" ;;
    *) ci_die "trivy: the scan itself failed (exit $status)" ;;
  esac
}

usage() {
  sed -n '2,25p' "$0" >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    pnpm)             cmd_pnpm "$@" ;;
    pip)              cmd_pip "$@" ;;
    playwright-pin)   cmd_playwright_pin "$@" ;;
    model-pin)        cmd_model_pin "$@" ;;
    alert-rule-tools) cmd_alert_rule_tools "$@" ;;
    db-tools)         cmd_db_tools "$@" ;;
    ratchet)          cmd_ratchet "$@" ;;
    evlog)            cmd_evlog "$@" ;;
    uv-lock)          cmd_uv_lock "$@" ;;
    secrets)          cmd_secrets "$@" ;;
    semgrep)          cmd_semgrep "$@" ;;
    trivy)            cmd_trivy "$@" ;;
    *)
      echo "audit.sh: unknown subcommand '${sub}'" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
