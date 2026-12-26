#!/usr/bin/env bash
# smoke-web.sh — what search engines see of, and are told about, the deployed marketing site.
#
# Subcommands:
#   audit   Crawl every sitemap URL and every internal link they carry, and fail
#           on what a site audit flags: a non-200 or redirecting sitemap URL, a
#           canonical pointing elsewhere, noindex, a missing title/description,
#           invalid JSON-LD, an hreflang target outside the sitemap, an internal
#           link that redirects or errors, a vanity short link that does not
#           redirect.
#   squirrel
#           Audit the site as a plain `squirrel audit --level full` does, with squirrelscan
#           (pinned below, sha256-checked): every sitemap page and every page they link
#           to, every category at squirrel's defaults, links to other sites checked on
#           the live site, and hold
#           it to a baseline (scripts/ci/baselines/squirrel-live.txt by default): a
#           finding on a page, check and item the baseline does not list, or a
#           category scoring below its line, fails. A fixed finding or a raised score
#           is dropped from the baseline file in place, for `tighten` to propose. The
#           config is config/squirrel.toml.
#   tighten
#           Open (or update) the PR that commits the baseline a full crawl tightened,
#           when it did.
#   edge-cache
#           Read one page of each kind until Cloudflare answers it from its edge cache, and
#           fail on a page it never does, or on a page made for one visitor that it does.
#   indexnow
#           Submit to IndexNow the pages this deploy changed: the files changed
#           since the last run whose production deploy succeeded and whose IndexNow
#           job did not fail, mapped to their
#           URLs and split into updated/deleted against the live sitemap. Extra
#           arguments pass through (--dry-run prints the list, --previous <sha>
#           overrides the lookup).
#
# Post-deploy alerting: seo-crawl.yml runs audit, squirrel and edge-cache behind the production deploy, so
# a red run never blocks or rolls back the deploy. audit env: SMOKE_BASE_URL
# (default https://heygaia.io), SMOKE_REPORT (optional JSON report path). For a local build whose pages name
# production: SMOKE_SITE_URL=https://heygaia.io SMOKE_BASE_URL=http://localhost:3000,
# SMOKE_PER_SITEMAP=N to sample.
# edge-cache env: SMOKE_BASE_URL.
# squirrel env: SMOKE_SITE_URL (default https://heygaia.io), SMOKE_SQUIRREL_BASELINE
# (default the live site's), SMOKE_SQUIRREL_UPDATE=1 to rewrite the baseline instead of
# checking it, GITHUB_OUTPUT (gets `alert`, the short message for deploy.sh notify, on a
# red crawl), SQUIRREL_CACHE (where the binary is kept; default RUNNER_TOOL_CACHE or ~/.cache).
# tighten env: GH_TOKEN (contents and pull-requests write), SMOKE_SQUIRREL_BASELINE.
# indexnow env: SMOKE_BASE_URL; GITHUB_SHA (default HEAD); GITHUB_REPOSITORY,
# GITHUB_RUN_ID, GH_TOKEN (actions:read), INDEXNOW_DEPLOY_WORKFLOW (the workflow file
# that declares the deploy, whose own runs are searched too), INDEXNOW_DEPLOY_JOB and
# INDEXNOW_JOB (the deploy and IndexNow job names it declares) to find the last
# notified deployed commit when --previous is not given.

set -euo pipefail
# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"
# shellcheck source=scripts/ci/lib/pinned-release.sh
source "$(dirname "$0")/lib/pinned-release.sh"

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

# squirrelscan release assets, one sha256 per platform (the release's manifest.json).
SQUIRREL_VERSION="0.0.133"
# squirrel's own cap on --max-pages: a full crawl stops only when no unvisited link is left.
SQUIRREL_MAX_PAGES=10000
squirrel_sha256() {
  case "$1" in
    linux-x64) echo 218640f509db522b54d1d899aac0ebb6a4defb9b045836cf94f10f8b19435465 ;;
    linux-arm64) echo b77e8e9d1f4c8d451b4ae99080c5668bb3ed398a6ea683511a64513e5f3f7818 ;;
    darwin-x64) echo 2fc517f35688ee04df82d23279d353ce372581fc7f675b8f44dcb6c54c0bedc4 ;;
    darwin-arm64) echo 930adc171230f632cf5f2e48c3ce891151aa5314979059825fe7615e5dd01aa7 ;;
    *) ci_die "smoke-web: no pinned squirrel build for $1" ;;
  esac
}

vanity_args() {
  node --input-type=module -e "
    const { vanityRedirects } = await import('$REPO_ROOT/apps/web/vanity-redirects.mjs');
    for (const { source } of vanityRedirects()) console.log('--vanity=' + source);
    for (const route of ['/discord-bot', '/slack-bot']) console.log('--vanity=' + route);
  "
}

cmd_audit() {
  local base="${SMOKE_BASE_URL:-https://heygaia.io}"
  local -a args=()
  local line
  while IFS= read -r line; do args+=("$line"); done < <(vanity_args)
  [ "${#args[@]}" -gt 0 ] || ci_die "smoke-web: no vanity redirects read from apps/web/vanity-redirects.mjs"
  [ -n "${SMOKE_REPORT:-}" ] && args+=("--out=$SMOKE_REPORT")
  [ -n "${SMOKE_SITE_URL:-}" ] && args+=("--site-url=$SMOKE_SITE_URL")
  [ -n "${SMOKE_PER_SITEMAP:-}" ] && args+=("--per-sitemap=$SMOKE_PER_SITEMAP")

  ci_group "SEO audit of $base"
  local status=0
  python3 -I "$REPO_ROOT/scripts/ci/lib/seo_audit.py" --base "$base" ${args[@]+"${args[@]}"} || status=$?
  ci_endgroup
  [ "$status" -eq 0 ] || ci_die "smoke-web: SEO audit of $base failed (findings above)"
  ci_ok "smoke-web: audit OK ($base clean)"
}

cmd_edge_cache() {
  local base="${SMOKE_BASE_URL:-https://heygaia.io}"
  python3 -I "$REPO_ROOT/scripts/ci/lib/edge_cache.py" --base "$base" "$@" \
    || ci_die "smoke-web: $base is not served from the edge cache as it should be (above)"
  ci_ok "smoke-web: edge-cache OK ($base answers from the edge)"
}

squirrel_platform() {
  local os arch
  case "$(uname -s)" in
    Linux) os=linux ;;
    Darwin) os=darwin ;;
    *) ci_die "smoke-web: squirrel has no build for $(uname -s)" ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) arch=x64 ;;
    aarch64 | arm64) arch=arm64 ;;
    *) ci_die "smoke-web: squirrel has no build for $(uname -m)" ;;
  esac
  echo "$os-$arch"
}

# Print the path of the pinned squirrel binary, downloading it once per cache.
install_squirrel() {
  local platform want dir bin
  platform="$(squirrel_platform)"
  want="$(squirrel_sha256 "$platform")"
  dir="${SQUIRREL_CACHE:-${RUNNER_TOOL_CACHE:-$HOME/.cache}/squirrel}/$SQUIRREL_VERSION"
  bin="$dir/squirrel-$platform"
  if [ ! -x "$bin" ] || ! digest_matches sha256 "$want" "$bin"; then
    mkdir -p "$dir"
    fetch_verified "smoke-web: squirrel $SQUIRREL_VERSION ($platform)" \
      "https://github.com/squirrelscan/squirrelscan/releases/download/v$SQUIRREL_VERSION/squirrel-$SQUIRREL_VERSION-$platform" \
      sha256 "$want" "$bin.part"
    chmod +x "$bin.part"
    mv -f "$bin.part" "$bin"
  fi
  echo "$bin"
}

SQUIRREL_WORK=""
stop_squirrel() {
  if [ -n "$SQUIRREL_WORK" ]; then rm -rf "$SQUIRREL_WORK"; fi
}

cmd_squirrel() {
  local site="${SMOKE_SITE_URL:-https://heygaia.io}"
  local baseline="${SMOKE_SQUIRREL_BASELINE:-$REPO_ROOT/scripts/ci/baselines/squirrel-live.txt}"
  local bin pages count status=0
  bin="$(install_squirrel)"
  SQUIRREL_WORK="$(mktemp -d)"
  trap stop_squirrel EXIT
  # Its own HOME: squirrel keeps the crawl there, which the ratchet reads, and a pinned user agent.
  mkdir -p "$SQUIRREL_WORK/home"

  local -a ratchet_args=()
  pages="$SQUIRREL_WORK/pages.txt"
  python3 -I "$REPO_ROOT/scripts/ci/lib/squirrel.py" pages --site "$site" --out "$pages"
  [ -n "${SMOKE_SQUIRREL_UPDATE:-}" ] || ratchet_args+=(--tighten)
  count="every linked page from $(grep -c . "$pages") sitemap"

  local -a run_env=(HOME="$SQUIRREL_WORK/home" SQUIRREL_NO_UPDATE=1 NO_TELEMETRY=1)
  # --level full follows every internal link, as a plain audit does; squirrel's page cap sits
  # far above the sitemap, and the ratchet fails if a sitemap page was missed.
  # A response time is the machine's, not the page's: three crawls of one 40-page sample
  # scored Performance 75, 77, 77 on 8, 3 and 2 slow-TTFB pages, and the full crawl flagged
  # 1,008 and then 1,336 pages an hour apart. Every other perf rule reads the page's bytes.
  local -a audit_args=(--level full --max-pages "$SQUIRREL_MAX_PAGES" --external-links
    --rule-exclude perf/ttfb --no-publish --format json -o "$SQUIRREL_WORK/report.json")

  ci_group "squirrel $SQUIRREL_VERSION audit of $count pages of $site"
  env -C "$SQUIRREL_WORK" "${run_env[@]}" "$bin" -c "$REPO_ROOT/config/squirrel.toml" audit "$site" \
    "${audit_args[@]}" || status=$?
  ci_endgroup
  [ "$status" -eq 0 ] || ci_die "smoke-web: squirrel could not audit $site (exit $status, output above)"

  if [ -n "${GITHUB_OUTPUT:-}" ]; then ratchet_args+=(--github-output "$GITHUB_OUTPUT"); fi
  python3 -I "$REPO_ROOT/scripts/ci/lib/squirrel.py" ratchet --site "$site" --home "$SQUIRREL_WORK/home" \
    --report "$SQUIRREL_WORK/report.json" --pages "$pages" --baseline "$baseline" \
    ${ratchet_args[@]+"${ratchet_args[@]}"} ${SMOKE_SQUIRREL_UPDATE:+--update} \
    || ci_die "smoke-web: squirrel on $site does not match its baseline (above)"
  ci_ok "smoke-web: squirrel OK ($count pages of $site within their baseline)"
}

cmd_tighten() {
  local baseline="${SMOKE_SQUIRREL_BASELINE:-$REPO_ROOT/scripts/ci/baselines/squirrel-live.txt}"
  local branch="chore/squirrel-baseline-tighten" existing
  local title="chore(seo): drop the findings the full crawl no longer sees"
  existing="$(gh pr list --head "$branch" --base master --state open --json number --jq '.[0].number')"
  if git -C "$REPO_ROOT" diff --quiet -- "$baseline"; then
    # A baseline PR an earlier crawl opened proposes what this crawl no longer sees.
    if [ -n "$existing" ]; then
      gh pr close "$existing" --delete-branch --comment "The latest full crawl no longer improves on the baseline, so this tightening would fail the next crawl."
    fi
    ci_ok "smoke-web: tighten OK (the crawl fixed nothing the baseline lists)"
    return 0
  fi
  git -C "$REPO_ROOT" config user.name "github-actions[bot]"
  git -C "$REPO_ROOT" config user.email "github-actions[bot]@users.noreply.github.com"
  git -C "$REPO_ROOT" checkout -B "$branch"
  git -C "$REPO_ROOT" add -- "$baseline"
  git -C "$REPO_ROOT" commit -m "$title"
  git -C "$REPO_ROOT" push --force origin "$branch"
  if [ -n "$existing" ]; then
    ci_ok "smoke-web: tighten OK (updated #$existing)"
    return 0
  fi
  gh pr create --base master --head "$branch" --title "$title" \
    --body "The full squirrelscan crawl of the live site no longer sees these findings, or scores a category higher, so its baseline drops them. Opened by \`smoke-web.sh tighten\`; generated by the crawl, not hand-edited."
  ci_ok "smoke-web: tighten OK (opened the baseline PR)"
}

cmd_indexnow() {
  local base="${SMOKE_BASE_URL:-https://heygaia.io}"
  python3 -I "$REPO_ROOT/scripts/ci/lib/indexnow.py" --repo "$REPO_ROOT" --site "$base" \
    --head "${GITHUB_SHA:-HEAD}" "$@" || ci_die "smoke-web: IndexNow submission for $base failed (above)"
  ci_ok "smoke-web: IndexNow OK ($base)"
}

main() {
  case "${1:-}" in
    audit) cmd_audit ;;
    squirrel) cmd_squirrel ;;
    tighten) cmd_tighten ;;
    edge-cache) shift; cmd_edge_cache "$@" ;;
    indexnow) shift; cmd_indexnow "$@" ;;
    *) echo "usage: $0 audit | squirrel | tighten | edge-cache | indexnow [--dry-run] [--previous <sha>]" >&2; exit 2 ;;
  esac
}

main "$@"
