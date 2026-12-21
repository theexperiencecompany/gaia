#!/usr/bin/env bash
# browser.sh — the real browsers a lane drives: finding them, and serving one.
#
# Subcommands:
#   locate          Find Chrome (google-chrome on the runner image) and the Obscura
#                   binary the obscura-bin build stage exported to
#                   $RUNNER_TEMP/obscura, install the Caddy self-host ships (the
#                   proxy a user's live view goes through) and the Fortress build
#                   the gaia-fortress image pins (its opt-in Chromium, which only Fortress's
#                   own identity test launches), and publish CHROMIUM_BIN /
#                   OBSCURA_BIN / CADDY_BIN / FORTRESS_BIN to $GITHUB_ENV. Any one
#                   missing fails: the browser slice never skips a scenario. A
#                   pinned release is fetched up to DOWNLOAD_ATTEMPTS times until
#                   it matches its digest, and never used unverified.
#   install-chromium
#                   Install the e2e runner's Chromium and its apt dependencies, up to
#                   INSTALL_ATTEMPTS times, INSTALL_RETRY_SECONDS apart: an Ubuntu
#                   mirror that 404s a package its index still names clears itself
#                   within seconds. The last attempt's error fails the lane.
#   install-playwright-chromium PYTHON
#                   Install the headless Chromium shell of the Playwright that PYTHON
#                   imports, with the same retries: for a base venv whose Playwright
#                   differs from the head's (regression-proof), and on a developer's
#                   machine, where no setup step installs it (`mise test:one`, the dev
#                   sim stack, `mise setup:deps`).
#   needs-playwright-chromium ARG...
#                   Exit 0 when these pytest arguments select a test that launches that
#                   shell: a path into apps/api/tests/integration/render, or a directory
#                   holding it. Node ids and flags are fine; a relative path is read from
#                   apps/api, where pytest runs. Exit 1 otherwise.
#
# Env contract:
#   locate        RUNNER_TEMP, GITHUB_ENV; CADDY_RELEASE_URL / CADDY_SHA512 and
#                 FORTRESS_RELEASE_URL / FORTRESS_SHA256 replace the pinned releases
#                 only for the script's own tests.
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"
# shellcheck source=scripts/ci/lib/pinned-release.sh
source "$(dirname "$0")/lib/pinned-release.sh"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
# The only tests that launch Playwright's headless Chromium shell (app.services.render).
PLAYWRIGHT_CHROMIUM_TESTS="$REPO_ROOT/apps/api/tests/integration/render"
# The Ubuntu mirror 404ed a package its own index named (run 139875169011, web-e2e-screen 2/2).
INSTALL_ATTEMPTS=3
INSTALL_RETRY_SECONDS="${INSTALL_RETRY_SECONDS:-5}"
# The Caddy self-host runs (caddy:2.10.2-alpine in docker-compose.selfhost.yml),
# and the sha512 of its linux_amd64 release from caddy_2.10.2_checksums.txt.
CADDY_VERSION=2.10.2
CADDY_RELEASE_URL="${CADDY_RELEASE_URL:-https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}/caddy_${CADDY_VERSION}_linux_amd64.tar.gz}"
CADDY_SHA512="${CADDY_SHA512:-747df7ee74de188485157a383633a1a963fd9233b71fbb4a69ddcbcc589ce4e2cc82dacf5dbbe136cb51d17e14c59daeb5d9bc92487610b0f3b93680b2646546}"

# Fortress is pinned once, in apps/api/Dockerfile's fortress-dist stage (its FORTRESS_*
# ARGs): CI installs the same release, checked against the same SHA-256, that the
# gaia-fortress image ships.
DOCKERFILE="$REPO_ROOT/apps/api/Dockerfile"

dockerfile_arg() {
  local value
  value="$(sed -n "s/^ARG $1=//p" "$DOCKERFILE")"
  [ -n "$value" ] || ci_die "no ARG $1 in $DOCKERFILE"
  echo "$value"
}

install_fortress() {
  local version platform sha256 url
  version="$(dockerfile_arg FORTRESS_VERSION)"
  case "$(uname -m)" in
    x86_64) platform=linux-x64 sha256="$(dockerfile_arg FORTRESS_SHA256_AMD64)" ;;
    aarch64 | arm64) platform=linux-arm64 sha256="$(dockerfile_arg FORTRESS_SHA256_ARM64)" ;;
    *) ci_die "no Fortress build for $(uname -m)" ;;
  esac
  url="${FORTRESS_RELEASE_URL:-https://github.com/tiliondev/fortress/releases/download/v${version}/fortress-v${version%%.*}-${platform}.tar.gz}"
  sha256="${FORTRESS_SHA256:-$sha256}"
  local dir="${RUNNER_TEMP:?RUNNER_TEMP required}/fortress"
  local archive="$dir.tar.gz"
  mkdir -p "$dir"
  fetch_verified "fortress ${version}" "$url" sha256 "$sha256" "$archive"
  tar -C "$dir" -xzf "$archive" --strip-components=1
  rm -f "$archive"
  echo "$dir/tilion"
}

install_caddy() {
  local dir="${RUNNER_TEMP:?RUNNER_TEMP required}/caddy"
  local archive="$dir/caddy.tar.gz"
  mkdir -p "$dir"
  fetch_verified "caddy ${CADDY_VERSION}" "$CADDY_RELEASE_URL" sha512 "$CADDY_SHA512" "$archive"
  tar -C "$dir" -xzf "$archive" caddy
  echo "$dir/caddy"
}

cmd_locate() {
  local chrome obscura caddy fortress
  chrome="$(command -v google-chrome)" || ci_die "google-chrome is not on this runner"
  obscura="${RUNNER_TEMP:?RUNNER_TEMP required}/obscura/obscura"
  [ -x "$obscura" ] || ci_die "no Obscura binary at $obscura (the obscura-bin build stage did not export one)"
  {
    echo "CHROMIUM_BIN=$chrome"
    echo "OBSCURA_BIN=$obscura"
  } >> "${GITHUB_ENV:?GITHUB_ENV required}"
  caddy="$(install_caddy)"
  echo "CADDY_BIN=$caddy" >> "$GITHUB_ENV"
  fortress="$(install_fortress)"
  echo "FORTRESS_BIN=$fortress" >> "$GITHUB_ENV"
  ci_ok "browsers: $("$chrome" --version), Obscura at $obscura, Fortress $(dockerfile_arg FORTRESS_VERSION) at $fortress, proxy $("$caddy" version)"
}

cmd_install_chromium() {
  local attempt
  for ((attempt = 1; attempt <= INSTALL_ATTEMPTS; attempt++)); do
    if pnpm exec e2e-web install chromium --with-deps; then
      return 0
    fi
    [ "$attempt" -lt "$INSTALL_ATTEMPTS" ] || break
    ci_warn "chromium install ${attempt}/${INSTALL_ATTEMPTS} failed, retrying in ${INSTALL_RETRY_SECONDS}s"
    sleep "$INSTALL_RETRY_SECONDS"
  done
  ci_die "chromium install failed after ${INSTALL_ATTEMPTS} attempts"
}

cmd_install_playwright_chromium() {
  local python="${1:?usage: browser.sh install-playwright-chromium <python>}" attempt
  for ((attempt = 1; attempt <= INSTALL_ATTEMPTS; attempt++)); do
    if "$python" -m playwright install chromium-headless-shell; then
      return 0
    fi
    [ "$attempt" -lt "$INSTALL_ATTEMPTS" ] || break
    ci_warn "playwright chromium install ${attempt}/${INSTALL_ATTEMPTS} failed, retrying in ${INSTALL_RETRY_SECONDS}s"
    sleep "$INSTALL_RETRY_SECONDS"
  done
  ci_die "playwright chromium install failed after ${INSTALL_ATTEMPTS} attempts"
}

cmd_needs_playwright_chromium() {
  local arg path
  for arg in "$@"; do
    [[ "$arg" == -* ]] && continue
    path="${arg%%::*}"
    [[ "$path" == /* ]] || path="$REPO_ROOT/apps/api/$path"
    if [ -d "$path" ]; then
      path="$(cd "$path" && pwd -P)"
    elif [ -e "$path" ]; then
      path="$(cd "$(dirname "$path")" && pwd -P)/$(basename "$path")"
    else
      continue
    fi
    if [[ "$path/" == "$PLAYWRIGHT_CHROMIUM_TESTS/"* || "$PLAYWRIGHT_CHROMIUM_TESTS/" == "$path/"* ]]; then
      return 0
    fi
  done
  return 1
}

usage() {
  sed -n '2,35p' "$0" >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    locate) cmd_locate "$@" ;;
    install-chromium) cmd_install_chromium "$@" ;;
    install-playwright-chromium) cmd_install_playwright_chromium "$@" ;;
    needs-playwright-chromium) cmd_needs_playwright_chromium "$@" ;;
    *)
      echo "browser.sh: unknown subcommand '${sub}'" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
