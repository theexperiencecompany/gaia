#!/usr/bin/env bash
# deploy.sh — shipping the built images to production and saying so.
#
# Subcommands:
#   plan                        Compute build.yml's deployment plan: should the
#                               backend prod deploy run, and were backend images
#                               published to GHCR without it (drift). Writes
#                               backend_deploy / backend_orphaned to
#                               $GITHUB_OUTPUT.
#   freshness                   Is $GITHUB_SHA still master's tip? Writes
#                               stale / tip to $GITHUB_OUTPUT; only the tip
#                               writes prod. FRESHNESS_BYPASS=true never skips.
#   stack                       `docker stack deploy` the production Swarm stack
#                               from the private gaia-infra checkout at .infra/.
#   migrate                     Before the rollout, run the release's data
#                               migrations (apps/api/scripts/post_deploy.py) as
#                               a one-shot Swarm job on the NEW apps image; a
#                               failure stops the deploy with nothing touched,
#                               and the rollout runs with no downtime.
#   verify                      Everything a deploy needs, without touching a
#                               single service — the rehearsal to run after
#                               changing the infra repo, the deploy key or
#                               the tailnet path.
#   smoke                       Read production as an anonymous visitor (the
#                               public pages and API reads in
#                               lib/prod-smoke-targets.toml, then a polite burst
#                               against the anonymous rate limit) and write
#                               verdict=pass|warn|fail|error and summary=. Fails
#                               on fail or error. It never changes production:
#                               a failure alerts, and rolling back is a person's
#                               call (action=rollback).
#   retag from-env|rolled-back  Re-point the :latest tags in GHCR at what
#                               production actually runs, so ":latest ==
#                               deployed" holds as an invariant.
#   notify                      Send one deploy-pipeline message to Discord and
#                               Slack (the channel Grafana alerts post to), from
#                               a fixed template per STATE.
#   failing-checks <sha>        The check-runs that failed on <sha>, as the cause
#                               lines a blocked message renders.
#   keep-web-static DIR         Copy a web build's content-hashed files (DIR is its
#                               .open-next/assets) to the bucket the worker reads
#                               for tabs opened before a deploy. Runs before the
#                               deploy, so no build is ever live without a copy.
#   served-commit               Record the commit prod's /health serves before
#                               a deploy (previous=, scopes the change list).
#   verify-commit               Fail unless prod's /health (and each bot's,
#                               when bots were deployed) serves the commit
#                               baked into the deployed image. Writes commit=.
#   verify-alert-rules          Fail unless the rules the running Grafana
#                               has loaded are exactly the uids in the
#                               repo's alert-rules.yaml.
#   web-smoke                   `smoke` for the website: its own pages, read past
#                               every cache, and the scripts they load.
#   changelog                   Commit subjects PREVIOUS..COMMIT (changes=).
#   unwedge                     On a master run: watch until its production deploys
#                               have started, and force-cancel any master run,
#                               this one included, parked past STUCK_LIMIT_SECS on
#                               a deployment gate nobody can release (no reviewers,
#                               no wait timer). Such a run holds build.yml's
#                               concurrency group, so every later deploy queues
#                               behind it forever.
#
# Env contract:
#   plan    REF, EVENT_NAME, DOCKER_RELEASE_RESULT (required); API_AFFECTED,
#           BOTS_AFFECTED, GITHUB_OUTPUT.
#   stack   GAIA_IMAGE_TAG / GAIA_BOTS_IMAGE_TAG / GAIA_GRAFANA_IMAGE_TAG pin
#           the images; empty falls through to the compose file's
#           ${VAR:-latest} defaults. Needs the `prod` docker context. Dies
#           before `docker stack deploy` when a rendered image is not in the
#           registry.
#           The browser hosts take GAIA_BROWSER_IMAGE_TAG, worked out here: their
#           running tag while no file in lib/browser-host-inputs.txt changed since.
#           Needs GITHUB_REPOSITORY and GH_TOKEN to read the change; without them
#           the hosts roll with the rest.
#   verify  as `stack`, minus the write.
#   smoke   PROD_ORIGIN, PROD_WEB_ORIGIN; GITHUB_OUTPUT, GITHUB_STEP_SUMMARY.
#           No secrets: every read is anonymous.
#   migrate GAIA_IMAGE_TAG as `stack`; MIGRATE_RELEASE_TIMEOUT_SECS,
#           MIGRATE_POLL_SECS. Needs the `prod` docker context and a GHCR
#           login (the job pulls the image).
#   retag   from-env: APPS_IMAGE_TAG / BOTS_IMAGE_TAG / GRAFANA_IMAGE_TAG.
#           rolled-back: ROLLBACK_MODE, IMAGE_DIGEST, DOCKER_CONTEXT, STACK;
#           re-points every service on one of our repos, grafana included.
#           Both need a GHCR login with packages:write.
#   notify  STATE (deploy_blocked | deploy_failed | deploy_succeeded |
#           recovered) with IMPACT, CAUSE, ACTION, and CLEARS_WHEN for the two
#           failure states — one template per state, never free prose. SUBJECT
#           tails the headline, RUN_LINK overrides the run URL, DRY_RUN renders
#           and length-guards without delivering. The legacy MESSAGE + COLOR
#           pair is still honored for callers that predate STATE.
#           DISCORD_WEBHOOK, SLACK_WEBHOOK (each attempted; a missing or failed
#           one fails the step); USERNAME.
#   failing-checks  <sha> [max]  GITHUB_REPOSITORY; GH_TOKEN or GITHUB_TOKEN.
#   served-commit  PROD_ORIGIN, GITHUB_OUTPUT.
#   web-smoke  PROD_ORIGIN, PROD_WEB_ORIGIN.
#   verify-commit  PROD_ORIGIN, GITHUB_OUTPUT; APPS_IMAGE_TAG (empty = latest),
#           BOTS_IMAGE_TAG, VERIFY_TIMEOUT_SECS, VERIFY_CONSECUTIVE,
#           VERIFY_POLL_SECS. Needs a GHCR login.
#   verify-alert-rules  ALERT_RULES_FILE, GRAFANA_VERIFY_TIMEOUT_SECS,
#           GRAFANA_VERIFY_POLL_SECS. Needs the `prod` docker context.
#   changelog  COMMIT, GITHUB_REPOSITORY, GITHUB_OUTPUT; PREVIOUS. Needs GH_TOKEN.
#   unwedge GITHUB_REPOSITORY, GITHUB_RUN_ID, GITHUB_OUTPUT (required);
#           STUCK_LIMIT_SECS. Needs actions:write. Writes reaped=<run ids>.
set -euo pipefail

# shellcheck source=scripts/ci/lib/log.sh
source "$(dirname "$0")/lib/log.sh"
# shellcheck source=scripts/ci/lib/image-repos.sh
source "$(dirname "$0")/lib/image-repos.sh"
# shellcheck source=scripts/ci/lib/webhook.sh
source "$(dirname "$0")/lib/webhook.sh"

BROWSER_HOST_SERVICES=(gaia-prod_browser-host gaia-prod_browser-host-fallback)

cmd_plan() {

  : "${REF:?REF is required}"
  : "${EVENT_NAME:?EVENT_NAME is required}"
  : "${API_AFFECTED:=false}"
  : "${BOTS_AFFECTED:=false}"
  # Job .result values: success | failure | cancelled | skipped. A 'skipped'
  # lane means "not affected", never a failure.
  : "${DOCKER_RELEASE_RESULT:?DOCKER_RELEASE_RESULT is required}"
  # Set by docker-release right after its push steps, independent of later
  # steps in that job (e.g. Discord command sync) that can fail afterwards and
  # flip the job's overall result to 'failure' even though images already
  # landed in GHCR. Empty/anything other than 'true' is treated as "no proof
  # of publish" -- never claim a publish happened without evidence.
  : "${BACKEND_IMAGES_PUBLISHED:=false}"
  : "${MANUAL_MODE_INPUT:=}"
  : "${MANUAL_MODE_EVENT:=}"
  # quality-gate result from the caller (phase=deploy). 'success' default keeps
  # the legacy manual/dispatch flow gate-free. A failed gate must never deploy.
  : "${GATE_RESULT:=success}"

  backend_affected=false
  [[ "$API_AFFECTED" = "true" ]] || [[ "$BOTS_AFFECTED" = "true" ]] && backend_affected=true

  backend_deploy=false
  # An explicit operator mode that deliberately skips the deploy is NOT drift —
  # flagging it as an orphan turns every routine `deployment_mode=none` run into
  # a false alarm.
  deliberate_backend_skip=false

  manual_mode="${MANUAL_MODE_INPUT:-}"
  if [[ -z "$manual_mode" ]]; then
    manual_mode="${MANUAL_MODE_EVENT:-}"
  fi
  if [[ -z "$manual_mode" ]]; then
    manual_mode="auto"
  fi

  on_master=false
  [[ "$REF" = "refs/heads/master" ]] && on_master=true

  gate_passed=false
  [[ "$GATE_RESULT" = "success" ]] && gate_passed=true

  if [[ "$on_master" = "false" ]]; then
    echo "Not on master; deploy jobs disabled."
  elif [[ "$EVENT_NAME" = "workflow_dispatch" ]]; then
    case "$manual_mode" in
      auto)
        if [[ "$gate_passed" = "true" ]] && [[ "$backend_affected" = "true" ]] && [[ "$DOCKER_RELEASE_RESULT" = "success" ]]; then
          backend_deploy=true
        fi
        ;;
      # Explicit operator override bypasses affected-detection AND lane-result
      # gating -- this is the documented self-heal remedy for drift:
      # `deployment_mode=deploy` redeploys whatever is currently tagged :latest
      # in GHCR, regardless of what this run's build lane decided.
      deploy)
        backend_deploy=true
        ;;
      none)
        deliberate_backend_skip=true
        ;;
      *)
        echo "::error::Invalid deployment_mode '$manual_mode'. Use auto, deploy, or none."
        exit 1
        ;;
    esac
  else
    # Automatic push-triggered plan (build.yml phase=deploy, called from ci.yml with the gate's result).
    if [[ "$gate_passed" = "true" ]] && [[ "$backend_affected" = "true" ]] && [[ "$DOCKER_RELEASE_RESULT" = "success" ]]; then
      backend_deploy=true
    fi
  fi

  # Orphan detection: immutable images landed in GHCR but the deploy that
  # would roll them out did not run this time, for ANY reason (lane failure,
  # cancellation, a failed quality gate, or the plan deciding not to deploy).
  # :latest does not move in that case (it is re-pointed only after a
  # successful deploy), so production is unaffected — the drift is master
  # being ahead of what runs. Scoped to master:
  # off-master manual builds intentionally never deploy and must not be
  # reported as drift. A deploy the operator explicitly excluded via a manual
  # mode is not drift either.
  backend_orphaned=false
  if [[ "$on_master" = "true" ]]; then
    if [[ "$BACKEND_IMAGES_PUBLISHED" = "true" ]] && [[ "$backend_deploy" != "true" ]] && [[ "$deliberate_backend_skip" != "true" ]]; then
      backend_orphaned=true
    fi
  fi

  {
    echo "backend_deploy=$backend_deploy"
    echo "backend_orphaned=$backend_orphaned"
    echo "docker_release_result=$DOCKER_RELEASE_RESULT"
  } >> "$GITHUB_OUTPUT"

  echo "Deploy plan => backend: $backend_deploy"
  echo "Orphan check => backend_orphaned: $backend_orphaned"
  echo "  docker-release result: $DOCKER_RELEASE_RESULT (images_published=$BACKEND_IMAGES_PUBLISHED)"
}

# _stack_images_exist <rendered stack> — every image of ours the stack names is
# in the registry, or die naming each missing ref before any service is touched.
# Third-party images are pinned and immutable, and probing them would spend
# Docker Hub's anonymous pull budget on every deploy.
_stack_images_exist() {
  local images image missing=""
  images=$(yq '.services[].image' <<< "$1" | sort -u) || ci_die "deploy stack: cannot read the images from the rendered stack"
  while IFS= read -r image; do
    [[ "$image" == "$GHCR_NAMESPACE/"* ]] || continue
    docker manifest inspect "$image" > /dev/null 2>&1 || missing+="  $image"$'\n'
  done <<< "$images"
  [[ -z "$missing" ]] || ci_die "deploy stack: images missing from the registry, nothing was rolled out:"$'\n'"${missing%$'\n'}"
}

# _browser_image_tag <new tag> — the tag the browser hosts run after this deploy: the
# one they run now while nothing they are made of changed since, else the new one.
# Replacing a host closes every browser open on it, and nine deploys in ten touch none
# of its files. Anything that cannot be told (no host yet, an unreadable tag, a compare
# that failed or is not a plain step forward) takes the new tag.
_browser_image_tag() {
  local new="$1" running host
  running=$(docker --context prod service inspect "${BROWSER_HOST_SERVICES[@]}" \
    --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}' 2> /dev/null \
    | sed -E 's/@.*//; s/.*://' | sort -u) || running=""
  # <YYMM.DD>.<short sha>, alike on every host; anything else is rolled.
  if [[ ! "$running" =~ ^[0-9.]+\.[0-9a-f]{7,40}$ ]] || [[ ! "$new" =~ ^[0-9.]+\.[0-9a-f]{7,40}$ ]]; then
    echo "$new"
    return
  fi
  host=$(gh api "repos/${GITHUB_REPOSITORY:-}/compare/${running##*.}...${new##*.}" \
    --jq 'if (.status == "ahead" or .status == "identical") and (.files | length) < 300
          then "read", (.files[] | .filename, (.previous_filename // empty)) else "unknown" end') || host=unknown
  if [[ "${host%%$'\n'*}" == read ]] && ! _touches_browser_host "$host" \
    && docker manifest inspect "$GHCR_NAMESPACE/$FORTRESS_IMAGE_REPO:$running" > /dev/null 2>&1; then
    echo "$running"
  else
    echo "$new"
  fi
}

# _touches_browser_host <changed files, one per line>
_touches_browser_host() {
  local input
  while IFS= read -r input; do
    [[ -n "$input" && "$input" != \#* ]] || continue
    if [[ "$input" == */ ]]; then
      grep -q "^${input//./\\.}" <<< "$1" && return 0
    else
      grep -qxF "$input" <<< "$1" && return 0
    fi
  done < "$(dirname "${BASH_SOURCE[0]}")/lib/browser-host-inputs.txt"
  return 1
}

_cmd_swarm_stack() {

  local MODE="$1"
  STACK_FILE=".infra/docker/docker-compose.prod.yml"
  OBS_DIR=".infra/docker/observability"

  OBS_CFG_HASH=$(cat \
    "$OBS_DIR/prometheus.yml" \
    "$OBS_DIR/loki-config.yaml" \
    "$OBS_DIR/promtail-config.yaml" \
    "$OBS_DIR/blackbox.yml" \
    "$OBS_DIR/rabbitmq-enabled-plugins" \
    | sha256sum | cut -c1-12)
  export OBS_CFG_HASH
  GAIA_BROWSER_IMAGE_TAG=$(_browser_image_tag "${GAIA_IMAGE_TAG:-}")
  export GAIA_BROWSER_IMAGE_TAG
  if [[ "$GAIA_BROWSER_IMAGE_TAG" == "${GAIA_IMAGE_TAG:-}" ]]; then
    echo "Browser hosts: ${GAIA_BROWSER_IMAGE_TAG:-latest}, like the rest of the stack"
  else
    echo "Browser hosts: stay on $GAIA_BROWSER_IMAGE_TAG, nothing they are made of changed"
  fi

  case "$MODE" in
    deploy)
      _stack_images_exist "$(docker --context prod stack config -c "$STACK_FILE")"
      # --prune: a service dropped from the stack file is removed, not left running its last image.
      docker --context prod stack deploy \
        --with-registry-auth \
        --prune \
        -c "$STACK_FILE" \
        gaia-prod
      ;;
    verify)
      rendered=$(docker --context prod stack config -c "$STACK_FILE")
      echo "::group::Rendered stack (services and images)"
      echo "$rendered" | yq '.services | map_values(.image)'
      echo "::endgroup::"
      echo "deploy verify: OK (infra ref $(git -C .infra rev-parse --short HEAD), obs config hash $OBS_CFG_HASH, $(echo "$rendered" | yq '.services | length') services)"
      ;;
    *)
      echo "deploy.sh: unknown stack mode '$MODE' (deploy|verify)" >&2
      exit 2
      ;;
  esac
}

# The pre-rollout migrations (cmd_migrate): the release step
# (apps/api/scripts/post_deploy.py) runs every pending data migration while the
# old build still serves.
_MIGRATE_TEMPLATE="gaia-prod_gaia-backend"
_MIGRATE_RELEASE_STEP=(python -m scripts.post_deploy --apply)
# Job services not yet removed: the EXIT trap reads it, so no exit path leaves one behind.
_MIGRATE_JOBS=""
_MIGRATE_ENV_FILE=""
_MIGRATE_JOB_EXIT=""

_migrate_docker() { docker --context prod "$@"; }

_migrate_job_logs() {
  ci_group "Logs of $1"
  _migrate_docker service logs --raw "$1" 2>&1 || ci_warn "deploy migrate: could not read the logs of $1"
  ci_endgroup
}

_migrate_remove_job() {
  _migrate_docker service rm "$1" > /dev/null \
    || ci_warn "deploy migrate: could not remove the job service $1 — remove it on the VM"
  _MIGRATE_JOBS="${_MIGRATE_JOBS/ $1/}"
}

# _migrate_job <kind> <timeout secs> <command...> — run command as a one-shot
# job on the new image with the backend's secrets, networks, env and working
# directory, and set _MIGRATE_JOB_EXIT to its exit code. Dies when the job never
# ran to an exit (rejected, shut down, or past the timeout).
_migrate_job() {
  local kind="$1" timeout="$2"
  shift 2
  local name template secret network workdir args=()
  name="gaia-migrate-${kind}-${GITHUB_RUN_ID:-local}-$(date +%s)"
  template=$(_migrate_docker service inspect "$_MIGRATE_TEMPLATE" --format '{{json .Spec.TaskTemplate}}') \
    || ci_die "deploy migrate: cannot inspect $_MIGRATE_TEMPLATE, whose secrets, networks and env the job copies"

  # The env goes through a 0600 file, never argv or the log.
  _MIGRATE_ENV_FILE=$(mktemp)
  chmod 600 "$_MIGRATE_ENV_FILE"
  jq -r '.ContainerSpec.Env // [] | .[]' <<< "$template" > "$_MIGRATE_ENV_FILE"
  args+=(--env-file "$_MIGRATE_ENV_FILE")
  # A job cannot mount JuiceFS and reads no files: trying cost every deploy 57 s.
  args+=(--env JUICEFS_MOUNT=off)
  while IFS= read -r secret; do
    [[ -z "$secret" ]] || args+=(--secret "$secret")
  done < <(jq -r '.ContainerSpec.Secrets // [] | .[] | "source=\(.SecretName),target=\(.File.Name)"' <<< "$template")
  while IFS= read -r network; do
    [[ -z "$network" ]] || args+=(--network "$network")
  done < <(jq -r '.Networks // [] | .[].Target' <<< "$template")
  workdir=$(jq -r '.ContainerSpec.Dir // empty' <<< "$template")
  [[ -z "$workdir" ]] || args+=(--workdir "$workdir")

  echo "deploy migrate: starting the $kind job $name on $_MIGRATE_IMAGE: $*"
  _MIGRATE_JOBS="$_MIGRATE_JOBS $name"
  _migrate_docker service create --detach --quiet --with-registry-auth \
    --name "$name" --label "gaia.migrate=$kind" \
    --mode replicated-job --restart-condition none \
    "${args[@]}" "$_MIGRATE_IMAGE" "$@" > /dev/null \
    || ci_die "deploy migrate: could not create the $kind job $name"
  rm -f "$_MIGRATE_ENV_FILE"
  _MIGRATE_ENV_FILE=""

  local deadline=$(( $(date +%s) + timeout )) task status="{}" state code
  while :; do
    task=$(_migrate_docker service ps "$name" --quiet --no-trunc | head -n 1) \
      || ci_die "deploy migrate: cannot list the task of the $kind job $name"
    state=""
    if [[ -n "$task" ]]; then
      status=$(_migrate_docker inspect "$task" --format '{{json .Status}}') \
        || ci_die "deploy migrate: cannot inspect task $task of the $kind job $name"
      state=$(jq -r '.State' <<< "$status")
    fi
    case "$state" in
      complete | failed) break ;;
      rejected | shutdown | orphaned | remove)
        _migrate_job_logs "$name"
        ci_die "deploy migrate: the $kind job $name never ran to an exit (task $state: $(jq -r '.Err // "no error given"' <<< "$status"))"
        ;;
    esac
    if (( $(date +%s) >= deadline )); then
      _migrate_job_logs "$name"
      ci_die "deploy migrate: the $kind job $name did not finish within ${timeout}s (task ${state:-not scheduled yet})"
    fi
    sleep "${MIGRATE_POLL_SECS:-5}"
  done

  _migrate_job_logs "$name"
  code=$(jq -r '.ContainerStatus.ExitCode // empty' <<< "$status")
  [[ -n "$code" ]] || ci_die "deploy migrate: the $kind job $name ended $state with no exit code"
  _migrate_remove_job "$name"
  _MIGRATE_JOB_EXIT="$code"
  echo "deploy migrate: the $kind job exited $code"
}

# On every exit: no job service outlives the step.
_migrate_on_exit() {
  local rc=$? job
  [[ -z "$_MIGRATE_ENV_FILE" ]] || rm -f "$_MIGRATE_ENV_FILE"
  for job in $_MIGRATE_JOBS; do
    _migrate_remove_job "$job"
  done
  exit "$rc"
}

cmd_migrate() {
  _MIGRATE_IMAGE="$GHCR_NAMESPACE/${APPS_IMAGE_REPOS[0]}:${GAIA_IMAGE_TAG:-latest}"
  trap _migrate_on_exit EXIT

  _migrate_job release "${MIGRATE_RELEASE_TIMEOUT_SECS:-1800}" "${_MIGRATE_RELEASE_STEP[@]}"
  [[ "$_MIGRATE_JOB_EXIT" = 0 ]] \
    || ci_die "deploy migrate: the release's migrations failed (exit $_MIGRATE_JOB_EXIT) — nothing was rolled out"
  ci_ok "deploy migrate: the release's migrations ran — the rollout runs with no downtime"
}

cmd_retag() {

  MODE="${1:?usage: deploy.sh retag from-env|rolled-back}"


  # repo_of ghcr.io/org/name:tag[@digest] -> ghcr.io/org/name
  repo_of() {
    local ref="${1%%@*}"
    local base="${ref##*/}"
    if [[ "$base" == *:* ]]; then
      echo "${ref%:*}"
    else
      echo "$ref"
    fi
  }

  is_deployed_repo() {
    local name
    for name in "${APPS_IMAGE_REPOS[@]}" "$FORTRESS_IMAGE_REPO" "${BOTS_IMAGE_REPOS[@]}" "$GRAFANA_IMAGE_REPO"; do
      [[ "$1" == "$GHCR_NAMESPACE/$name" ]] && return 0
    done
    return 1
  }

  retag() {
    local ref="$1" repo
    repo=$(repo_of "$ref")
    echo "Pointing $repo:latest -> $ref"
    docker buildx imagetools create -t "$repo:latest" "$ref"
  }

  case "$MODE" in
    from-env)
      retagged=false
      if [[ -n "${APPS_IMAGE_TAG:-}" ]]; then
        for repo in "${APPS_IMAGE_REPOS[@]}" "$FORTRESS_IMAGE_REPO"; do
          retag "$GHCR_NAMESPACE/$repo:$APPS_IMAGE_TAG"
        done
        retagged=true
      fi
      if [[ -n "${BOTS_IMAGE_TAG:-}" ]]; then
        for repo in "${BOTS_IMAGE_REPOS[@]}"; do
          retag "$GHCR_NAMESPACE/$repo:$BOTS_IMAGE_TAG"
        done
        retagged=true
      fi
      if [[ -n "${GRAFANA_IMAGE_TAG:-}" ]]; then
        retag "$GHCR_NAMESPACE/$GRAFANA_IMAGE_REPO:$GRAFANA_IMAGE_TAG"
        retagged=true
      fi
      if [[ "$retagged" = "false" ]]; then
        echo "No concrete tags were passed — stack was deployed from :latest, alias already correct."
      fi
      ;;

    rolled-back)
      # No defaults: the caller owns the context/stack names (they are the same
      # literals the rollback job's own docker commands use). A silent default
      # here could target a different cluster than the rollback just touched.
      : "${ROLLBACK_MODE:?ROLLBACK_MODE is required}"
      : "${DOCKER_CONTEXT:?DOCKER_CONTEXT is required}"
      : "${STACK:?STACK is required}"
      if [[ "$ROLLBACK_MODE" = "digest" ]]; then
        # Digest rollback only touches gaia-backend, on the gaia
        # repo — re-point exactly that repo's :latest at the pinned ref.
        : "${IMAGE_DIGEST:?IMAGE_DIGEST is required for digest mode}"
        retag "$IMAGE_DIGEST"
      else
        # `service rollback` restored each service's previous spec; read the
        # image each service now runs and re-point its repo's :latest at it.
        # Every service on one of OUR repos counts, grafana included, rather
        # than a hand-kept name list that once left grafana's :latest on the
        # build it had just been rolled away from. Keyed by repo and pinned by
        # DIGEST: deduping whole `repo:tag@digest` refs let services sharing a
        # repo issue one retag each, so :latest landed on whichever sorted last.
        local services svc image repo targets="" conflicts
        services="$(docker --context "$DOCKER_CONTEXT" stack services "$STACK" --format '{{.Name}}')"
        while IFS= read -r svc; do
          [[ -n "$svc" ]] || continue
          image="$(docker --context "$DOCKER_CONTEXT" service inspect "$svc" \
            --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}')"
          repo="$(repo_of "$image")"
          is_deployed_repo "$repo" || continue
          if [[ "$image" == *@* ]]; then
            targets+="$repo $repo@${image#*@}"$'\n'
          else
            targets+="$repo $image"$'\n'
          fi
        done <<< "$services"
        targets="$(printf '%s' "$targets" | sort -u)"
        if [[ -z "$targets" ]]; then
          echo "::error::rolled-back retag: no service in stack $STACK runs one of our images"
          exit 1
        fi
        # One repo, two images: prod is split across builds and :latest can
        # name only one of them, so moving it would make the alias a guess.
        conflicts="$(awk '{n[$1]++; l[$1] = l[$1] $2 "\n"} END {for (r in n) if (n[r] > 1) printf "%s", l[r]}' <<< "$targets")"
        if [[ -n "$conflicts" ]]; then
          echo "::error::rolled-back retag: services on one repo run different images — :latest left unchanged"
          printf '%s\n' "$conflicts"
          exit 1
        fi
        while IFS=' ' read -r _repo target; do
          retag "$target"
        done <<< "$targets"
      fi
      ;;

    *)
      echo "::error::retag-latest-alias: unknown mode '$MODE' (use from-env or rolled-back)"
      exit 1
      ;;
  esac
}

cmd_smoke() {
  : "${PROD_ORIGIN:?PROD_ORIGIN is required}"
  : "${PROD_WEB_ORIGIN:?PROD_WEB_ORIGIN is required}"
  # Extra arguments pass through (prod_smoke.py --help); the workflow passes none.
  python3 -I "$(dirname "$0")/lib/prod_smoke.py" --api "$PROD_ORIGIN" --web "$PROD_WEB_ORIGIN" "$@" \
    || ci_die "deploy smoke: production fails an anonymous visitor, or the smoke could not decide (verdict above)"
  ci_ok "deploy smoke: OK ($PROD_ORIGIN and $PROD_WEB_ORIGIN answer an anonymous visitor as expected; warnings above, if any)"
}

# A message is a state, its impact, the cause, the action and what clears it —
# eight content lines, no prose. Past that nobody reads it and the template has
# drifted, so notify refuses to send (see the guard in cmd_notify).
_NOTIFY_MAX_LINES=8
# Continuation lines sit under the first line's text: "Cause: " is seven
# characters, so eight spaces aligns just past it on every block.
_NOTIFY_INDENT="        "

# _notify_headline <glyph> <title> — the one line that names the state, with
# SUBJECT's specifics after it when the caller has any.
_notify_headline() {
  if [[ -n "${SUBJECT:-}" ]]; then
    printf '%s %s — %s\n' "$1" "$2" "$SUBJECT"
  else
    printf '%s %s\n' "$1" "$2"
  fi
}

# _notify_block <label> <text> — one labelled paragraph: `Label: first line`,
# every further line aligned under it. Empty text prints nothing at all, so a
# state with nothing to clear simply has no Clears-when line; a blank line
# inside a field (a YAML block scalar keeps its trailing newline) is dropped
# rather than sent as an indented whitespace line.
_notify_block() {
  local label="$1" text="$2" line first=true
  [[ -n "$text" ]] || return 0
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    if [[ "$first" = true ]]; then
      printf '%s: %s\n' "$label" "$line"
      first=false
    else
      printf '%s%s\n' "$_NOTIFY_INDENT" "$line"
    fi
  done <<< "$text"
}

# _notify_state_color — the state's own colour. Read outside the command
# substitution that renders the body, so the choice is not lost with it.
_notify_state_color() {
  case "$STATE" in
    deploy_blocked | deploy_failed) printf '%s\n' "#ff6b6b" ;;
    deploy_succeeded | recovered) printf '%s\n' "#48f442" ;;
    *)
      ci_die "deploy notify: unknown STATE '$STATE' (deploy_blocked|deploy_failed|deploy_succeeded|recovered)"
      ;;
  esac
}

# _notify_state_message — one template per state, on stdout. Every field a state
# cannot do without is required here rather than defaulted: a missing one is
# template drift, and an empty slot would send a message that says nothing.
_notify_state_message() {
  local glyph title cause_label clears_required=false
  case "$STATE" in
    deploy_blocked) glyph="⛔"; title="DEPLOY BLOCKED"; cause_label="Cause"; clears_required=true ;;
    deploy_failed) glyph="❌"; title="DEPLOY FAILED"; cause_label="Cause"; clears_required=true ;;
    deploy_succeeded) glyph="✅"; title="DEPLOY SUCCEEDED"; cause_label="Shipped" ;;
    recovered) glyph="🟢"; title="RECOVERED"; cause_label="Cause" ;;
    *) ci_die "deploy notify: unknown STATE '$STATE' (deploy_blocked|deploy_failed|deploy_succeeded|recovered)" ;;
  esac

  # Required, not defaulted: a missing field is template drift, and an empty slot
  # sends a message that says nothing.
  : "${IMPACT:?IMPACT is required for STATE=$STATE}"
  : "${CAUSE:?CAUSE is required for STATE=$STATE}"
  : "${ACTION:?ACTION is required for STATE=$STATE}"
  [[ "$clears_required" = false ]] || : "${CLEARS_WHEN:?CLEARS_WHEN is required for STATE=$STATE}"

  _notify_headline "$glyph" "$title"
  _notify_block "Prod" "$IMPACT"
  echo
  # CAUSE is the antecedent: for a success it is what shipped.
  _notify_block "$cause_label" "$CAUSE"
  _notify_block "Do" "$ACTION"
  _notify_block "Clears when" "${CLEARS_WHEN:-}"
}

cmd_notify() {
  USERNAME="${USERNAME:-Gaia Deploy Bot}"

  local message
  if [[ -n "${STATE:-}" ]]; then
    COLOR="${COLOR:-$(_notify_state_color)}"
    message="$(_notify_state_message)"
  else
    # Legacy callers still get the free-text path they were written against.
    : "${MESSAGE:?MESSAGE (or STATE) is required}"
    : "${COLOR:?COLOR is required}"
    message="$MESSAGE"
  fi

  local link="${RUN_LINK:-}"
  if [[ -z "$link" ]] && [[ -n "${GITHUB_RUN_ID:-}" ]]; then
    link="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"
  fi
  [[ -n "$link" ]] && message+=$'\n'"$link"

  # Always log the full message first, so the run itself records what was (or
  # failed to be) delivered even when a webhook call is lost.
  echo "Deploy notification:"
  printf '%s\n' "$message"

  # Blank lines separate blocks and are not content; everything else is. Loud on
  # overflow: a template that grew past its budget must fail here, in the run
  # that can be fixed, not arrive in the channel as an essay.
  local content_lines
  content_lines=$(grep -c . <<< "$message" || true)
  if (( content_lines > _NOTIFY_MAX_LINES )); then
    ci_die "deploy notify: message is ${content_lines} content lines (max ${_NOTIFY_MAX_LINES}) — shorten the ${STATE:-MESSAGE} template"
  fi

  if [[ "${DRY_RUN:-}" = "true" ]]; then
    ci_ok "deploy notify: dry run — rendered and length-guarded, not delivered"
    return 0
  fi

  # Discord and Slack embed limits sit near 4096 chars — truncate instead of 400ing.
  if [[ "${#message}" -gt 4000 ]]; then
    message="${message:0:4000}"$'\n'"…(truncated)"
  fi

  local failed=() payload response
  if [[ -z "${DISCORD_WEBHOOK:-}" ]]; then
    failed+=("DISCORD_WEBHOOK is unset")
  else
    payload=$(jq -n --arg u "$USERNAME" --arg d "$message" --argjson c "$((16#${COLOR#\#}))" \
      '{username: $u, embeds: [{description: $d, color: $c}]}')
    # wait=true makes Discord return the created message, so the log proves
    # delivery and names the channel instead of trusting a bare 204.
    local sep="?"
    [[ "$DISCORD_WEBHOOK" == *\?* ]] && sep="&"
    if response=$(post_webhook Discord "${DISCORD_WEBHOOK}${sep}wait=true" "$payload"); then
      ci_ok "deploy notify: Discord OK (message $(jq -r .id <<< "$response") in channel $(jq -r .channel_id <<< "$response"))"
    else
      failed+=("Discord")
    fi
  fi

  if [[ -z "${SLACK_WEBHOOK:-}" ]]; then
    failed+=("SLACK_WEBHOOK is unset")
  else
    # Discord markdown bolds with **, Slack mrkdwn with a single *.
    payload=$(jq -n --arg t "${message//\*\*/*}" --arg c "$COLOR" --arg f "${message%%$'\n'*}" \
      '{attachments: [{color: $c, fallback: $f, text: $t, mrkdwn_in: ["text"]}]}')
    if post_webhook Slack "$SLACK_WEBHOOK" "$payload" > /dev/null; then
      ci_ok "deploy notify: Slack OK"
    else
      failed+=("Slack")
    fi
  fi

  if [[ "${#failed[@]}" -gt 0 ]]; then
    ci_die "deploy notify: not delivered — $(IFS=,; echo "${failed[*]}")"
  fi
}

# cmd_failing_checks <sha> [max] — the check-runs that failed on <sha>, as the
# cause lines a blocked message renders: `"<name> failed on <short sha>"`, then
# `"→ <html_url>"`, one pair per check.
#
# <max> (default 3) bounds how many are named, the rest collapsing to a count on
# the last name line — notify's eight-line budget is the whole message's, and a
# red gate can fail a dozen checks. "Required" is not in this payload (it lives
# in the branch-protection rule), so the discriminator is "failed": a skipped or
# neutral check is not a cause.
#
# Fails non-zero when the request does, because an empty answer from a broken
# lookup reads exactly like "nothing failed" and would send a cause-less alarm.
cmd_failing_checks() {
  local sha="${1:?usage: deploy.sh failing-checks <sha> [max]}"
  local max="${2:-3}"
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  local short="${sha:0:8}" rows name url shown=0 total

  if ! rows=$(gh api --paginate "repos/$GITHUB_REPOSITORY/commits/$sha/check-runs?per_page=100&filter=latest" \
    -H 'Accept: application/vnd.github+json' \
    --jq '.check_runs[]
      | select(.conclusion as $c
          | ["failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"] | index($c))
      | [.name, .html_url] | @tsv'); then
    ci_die "deploy failing-checks: the check-runs request for $short failed — the cause is unknown, not absent"
  fi

  if [[ -z "$rows" ]]; then
    echo "no failing check-runs reported on $short"
    return 0
  fi

  total=$(grep -c . <<< "$rows" || true)
  # while-read, not mapfile: macOS bash 3.2 (pytest.sh makes the same choice).
  while IFS=$'\t' read -r name url; do
    shown=$((shown + 1))
    if (( shown == max && total > max )); then
      printf '%s failed on %s (+%d more)\n' "$name" "$short" "$((total - max))"
    else
      printf '%s failed on %s\n' "$name" "$short"
    fi
    printf '→ %s\n' "$url"
    (( shown < max )) || break
  done <<< "$rows"
}

# image_commit <ref> — the GIT_COMMIT_SHA the image was built with (the same
# variable env_context()/resolveCommit() read at runtime). {{json .Image}} is one
# config for a single-platform image and a platform-keyed map for an index.
image_commit() {
  local ref="$1" shas
  shas=$(docker buildx imagetools inspect "$ref" --format '{{json .Image}}' \
    | jq -r '(if has("config") then [.] else [.[]] end)
        | [.[].config.Env // [] | .[] | select(startswith("GIT_COMMIT_SHA=")) | ltrimstr("GIT_COMMIT_SHA=")]
        | unique | .[]')
  [[ -n "$shas" ]] || ci_die "image $ref carries no GIT_COMMIT_SHA — cannot tell which commit it runs"
  [[ "$shas" != *$'\n'* ]] || ci_die "image $ref platforms disagree on GIT_COMMIT_SHA: ${shas//$'\n'/, }"
  echo "$shas"
}

# served_commit <url> — the `commit` a /health endpoint reports, empty when it
# reports none or is unreachable.
served_commit() {
  curl -fsS --connect-timeout 5 --max-time 10 "$1" | jq -r '.commit // empty'
}

# await_commit <url> <full sha> — passes once VERIFY_CONSECUTIVE spaced reads in a
# row serve the sha's short form. Replica coverage is convergence's job (every
# running task on the new spec, so one image); this proves that image serves the
# commit, through the public route a user hits.
await_commit() {
  local url="$1" want="${2:0:8}" got streak=0
  local deadline=$(( $(date +%s) + ${VERIFY_TIMEOUT_SECS:-180} ))
  while :; do
    got=$(served_commit "$url" || true)
    if [[ "$got" == "$want" ]]; then
      streak=$((streak + 1))
      (( streak >= ${VERIFY_CONSECUTIVE:-5} )) && break
    else
      streak=0
      if (( $(date +%s) >= deadline )); then
        ci_die "$url serves commit '${got:-<none>}', expected $want — prod is not running the deployed image"
      fi
    fi
    sleep "${VERIFY_POLL_SECS:-5}"
  done
  ci_ok "deploy verify-commit: $url serves $want"
}

# await_image <url> <ref> — await_commit for the commit the image was built from.
await_image() {
  local sha
  sha=$(image_commit "$2") || return 1
  await_commit "$1" "$sha"
}

cmd_verify_commit() {
  : "${PROD_ORIGIN:?PROD_ORIGIN is required}"
  : "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
  local apps_sha repo check checks=() failed=0
  apps_sha=$(image_commit "$GHCR_NAMESPACE/${APPS_IMAGE_REPOS[0]}:${APPS_IMAGE_TAG:-latest}")
  # Side by side: each one is over 20 s of spaced reads.
  await_commit "$PROD_ORIGIN/health" "$apps_sha" &
  checks+=("$!")
  # Bots are only redeployed when their tag was passed (see the converge step).
  if [[ -n "${BOTS_IMAGE_TAG:-}" ]]; then
    for repo in "${BOTS_IMAGE_REPOS[@]}"; do
      await_image "$PROD_ORIGIN/bots/${repo#gaia-bot-}/health" "$GHCR_NAMESPACE/$repo:$BOTS_IMAGE_TAG" &
      checks+=("$!")
    done
  fi
  for check in "${checks[@]}"; do
    wait "$check" || failed=1
  done
  (( failed == 0 )) || ci_die "deploy verify-commit: prod is not serving the deployed images"
  echo "commit=$apps_sha" >> "$GITHUB_OUTPUT"
}

# alert_rule_uid_diff <expected uids> <loaded uids> — newline lists in, one
# `missing <uid>` / `extra <uid>` line per difference out; empty when equal.
alert_rule_uid_diff() {
  comm -23 <(sort -u <<< "$1") <(sort -u <<< "$2") | sed 's/^/missing /'
  comm -13 <(sort -u <<< "$1") <(sort -u <<< "$2") | sed 's/^/extra /'
}

_GRAFANA_SERVICE="gaia-prod_grafana"
_GRAFANA_RULES_API="http://localhost:3000/api/v1/provisioning/alert-rules"

# alert_rule_uids — the rule uids in the rules file on stdin. Every rule opens its
# list item with its uid; yq is not on every runner that runs this.
alert_rule_uids() {
  sed -nE 's/^[[:space:]]*-[[:space:]]+uid:[[:space:]]+([A-Za-z0-9_-]+)[[:space:]]*$/\1/p'
}

# loaded_alert_rule_uids — the uids of the rules the running Grafana has loaded,
# read from its own API inside the container. File provisioning never deletes a
# rule that left the file, so the image's copy of the file is not what fires.
loaded_alert_rule_uids() {
  local cid
  cid=$(docker --context prod ps -q --filter "label=com.docker.swarm.service.name=$_GRAFANA_SERVICE")
  # none is a task not up yet, two is Swarm mid-roll: neither is the release to judge
  [[ "$(grep -c . <<< "$cid")" == 1 ]] || return 1
  # shellcheck disable=SC2016 # expanded inside the grafana container
  docker --context prod exec "$cid" sh -c \
    'curl -sf --max-time 10 -u "${GF_SECURITY_ADMIN_USER:-admin}:$(cat "$GF_SECURITY_ADMIN_PASSWORD__FILE")" "$0"' \
    "$_GRAFANA_RULES_API" \
    | python3 -c 'import json, sys; print("\n".join(rule["uid"] for rule in json.load(sys.stdin)))'
}

cmd_verify_alert_rules() {
  local file="${ALERT_RULES_FILE:-infra/docker/observability/grafana/provisioning/alerting/alert-rules.yaml}"
  [[ -s "$file" ]] || ci_die "deploy verify-alert-rules: $file is missing or empty"
  local expected loaded="" diff
  expected=$(alert_rule_uids < "$file")
  [[ -n "$expected" ]] || ci_die "deploy verify-alert-rules: $file declares no rule uids"
  local deadline=$(( $(date +%s) + ${GRAFANA_VERIFY_TIMEOUT_SECS:-120} ))
  # the old task still answers while Swarm rolls the new one, so a difference is retried too
  until loaded=$(loaded_alert_rule_uids) && diff=$(alert_rule_uid_diff "$expected" "$loaded") && [[ -z "$diff" ]]; do
    if (( $(date +%s) >= deadline )); then
      [[ -n "$loaded" ]] || ci_die "deploy verify-alert-rules: the $_GRAFANA_SERVICE task has no rules loaded"
      ci_die "deploy verify-alert-rules: the running Grafana has loaded different rules than $file: ${diff//$'\n'/, } (a rule removed from the file stays loaded until its uid is under deleteRules)"
    fi
    sleep "${GRAFANA_VERIFY_POLL_SECS:-5}"
  done
  ci_ok "deploy verify-alert-rules: the running Grafana has loaded exactly the $(wc -l <<< "$expected" | tr -d ' ') rules in $file"
}

# cmd_freshness — is this run still master's tip? Only the tip writes prod: a
# run behind it skips, and the tip ships everything it carried. Writes stale
# (true|false) and tip to $GITHUB_OUTPUT. FRESHNESS_BYPASS=true (an operator's
# explicit deploy dispatch) is never stale. A failed tip read fails the step,
# so a deploy never runs on a guess.
cmd_freshness() {
  : "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${GITHUB_SHA:?GITHUB_SHA is required}"
  local what="${FRESHNESS_WHAT:-Deploy}" tip
  if [[ "${FRESHNESS_BYPASS:-}" == "true" ]]; then
    echo "stale=false" >> "$GITHUB_OUTPUT"
    ci_ok "deploy freshness: explicit deploy dispatch, never skipped"
    return 0
  fi
  if ! tip="$(gh api "repos/${GITHUB_REPOSITORY}/git/ref/heads/master" --jq .object.sha)"; then
    echo "::error title=Freshness check failed::could not read master tip; nothing was deployed"
    return 1
  fi
  echo "tip=$tip" >> "$GITHUB_OUTPUT"
  if [[ "$tip" == "$GITHUB_SHA" ]]; then
    echo "stale=false" >> "$GITHUB_OUTPUT"
    ci_ok "deploy freshness: ${GITHUB_SHA:0:8} is master's tip"
    return 0
  fi
  echo "stale=true" >> "$GITHUB_OUTPUT"
  echo "::notice title=${what} skipped, superseded::${GITHUB_SHA:0:8} is behind master tip ${tip:0:8}; the tip ships everything it carried."
}

# R2's S3 API takes a Cloudflare API token as a key pair: the token's id, and the SHA-256 of its value.
# The deploy token is owned by the account, so only the account's verify endpoint knows it.
cmd_keep_web_static() {
  local assets="${1:?usage: deploy.sh keep-web-static ASSETS_DIR}"
  : "${CLOUDFLARE_API_TOKEN:?CLOUDFLARE_API_TOKEN is required}"
  : "${CLOUDFLARE_ACCOUNT_ID:?CLOUDFLARE_ACCOUNT_ID is required}"
  : "${WEB_STATIC_BUCKET:?WEB_STATIC_BUCKET is required}"
  local files token_id
  files="$(find "$assets/_next/static" -type f | wc -l | tr -d ' ')"
  if (( files == 0 )); then
    echo "::error title=Web build files missing::$assets/_next/static holds no files; nothing was copied"
    return 1
  fi
  token_id="$(curl -fsS -H "Authorization: Bearer ${CLOUDFLARE_API_TOKEN}" \
    "https://api.cloudflare.com/client/v4/accounts/${CLOUDFLARE_ACCOUNT_ID}/tokens/verify" | jq -er .result.id)"
  AWS_ACCESS_KEY_ID="$token_id" \
    AWS_SECRET_ACCESS_KEY="$(printf '%s' "$CLOUDFLARE_API_TOKEN" | sha256sum | cut -d' ' -f1)" \
    AWS_DEFAULT_REGION=auto \
    aws s3 sync --size-only --only-show-errors \
    --endpoint-url "https://${CLOUDFLARE_ACCOUNT_ID}.r2.cloudflarestorage.com" \
    "$assets/_next/static" "s3://${WEB_STATIC_BUCKET}/_next/static"
  ci_ok "deploy keep-web-static: kept $files files of this build"
}

cmd_web_smoke() {
  : "${PROD_ORIGIN:?PROD_ORIGIN is required}"
  : "${PROD_WEB_ORIGIN:?PROD_WEB_ORIGIN is required}"
  local lib
  lib="$(dirname "$0")/lib"
  python3 -I "$lib/prod_smoke.py" --api "$PROD_ORIGIN" --web "$PROD_WEB_ORIGIN" \
    --targets "$lib/web-smoke-targets.toml" --fresh "${GITHUB_RUN_ID:-local}-$RANDOM" "$@" \
    || ci_die "deploy web-smoke: the website fails a visitor, or the smoke could not decide (verdict above)"
  ci_ok "deploy web-smoke: OK ($PROD_WEB_ORIGIN serves its pages and their scripts)"
}

cmd_served_commit() {
  : "${PROD_ORIGIN:?PROD_ORIGIN is required}"
  : "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
  local previous
  # Informational (it scopes the success message's change list): an
  # unreachable prod is exactly when a fix must still be able to deploy.
  previous=$(served_commit "$PROD_ORIGIN/health") \
    || ci_warn "could not read the commit prod serves before this deploy"
  echo "previous=$previous" >> "$GITHUB_OUTPUT"
}

# cmd_changelog — commit subjects (PR titles for squash merges) from PREVIOUS to
# COMMIT; just COMMIT's own when the previous commit is unknown.
cmd_changelog() {
  : "${COMMIT:?COMMIT is required}"
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
  local subjects
  if [[ -n "${PREVIOUS:-}" ]]; then
    subjects=$(gh api "repos/$GITHUB_REPOSITORY/compare/$PREVIOUS...$COMMIT" \
      --jq '.commits | reverse | .[].commit.message | split("\n")[0]')
  else
    subjects=$(gh api "repos/$GITHUB_REPOSITORY/commits/$COMMIT" --jq '.commit.message | split("\n")[0]')
  fi
  local total
  total=$(grep -c . <<< "$subjects" || true)
  {
    echo "changes<<CHANGES_EOF"
    if (( total == 0 )); then
      echo "- no new commits since the previous deploy"
    else
      head -n 15 <<< "$subjects" | sed 's/^/- /'
    fi
    if (( total > 15 )); then
      echo "- …and $((total - 15)) more"
    fi
    echo "CHANGES_EOF"
  } >> "$GITHUB_OUTPUT"
}

# Written by an EXIT trap so a reap already done is reported even when a later
# request fails the step.
UNWEDGE_REAPED=""

# Force-cancel run $1 if its deployment gate is one nothing can release. A run that
# is writing production in another job is left until that ends.
_unwedge_run() {
  local run_id="$1" releasable state age writing
  # Empty means no deployment gate at all; "true" means a human or a timer
  # can still release it.
  releasable="$(gh api "${api}/${run_id}/pending_deployments" \
    --jq 'if length == 0 then "" else (map(.wait_timer > 0 or (.reviewers | length) > 0) | any) end')"
  if [[ "$releasable" != "false" ]]; then
    echo "unwedge: run ${run_id} is waiting on a gate that can be released (${releasable:-no deployment gate}) — leaving it"
    return 0
  fi
  state="$(gh api "${api}/${run_id}/jobs?filter=latest&per_page=100" --jq "
    ([.jobs[] | select(.status == \"waiting\") | now - (.started_at | fromdateiso8601)] | max // 0 | floor | tostring) + \" \"
    + ([.jobs[] | select(.status == \"in_progress\" and (.name | test(\"${backend}|${web}|${links}\")))] | length | tostring)")"
  read -r age writing <<< "$state"
  if ((age <= limit || writing > 0)); then
    echo "unwedge: run ${run_id} gate waiting ${age}s (limit ${limit}s), ${writing} deploy(s) writing — leaving it for now"
    return 0
  fi
  if ! gh api -X POST "${api}/${run_id}/force-cancel" > /dev/null; then
    [[ "$(gh api "${api}/${run_id}" --jq .status)" == completed ]] ||
      ci_die "unwedge: could not force-cancel run ${run_id}"
    echo "unwedge: run ${run_id} ended before its cancel; a newer push cancels it too"
    return 0
  fi
  ci_warn "unwedge: force-cancelled run ${run_id} — its deployment gate had no reviewers or timer and sat waiting ${age}s"
  UNWEDGE_REAPED="${UNWEDGE_REAPED:+$UNWEDGE_REAPED }${run_id}"
}

cmd_unwedge() {
  : "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
  : "${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
  : "${GITHUB_OUTPUT:?GITHUB_OUTPUT is required}"
  # A releasable gate clears in ~1 s on every healthy deploy; waiting for a
  # machine or for an older deploy is "queued" or "pending", never "waiting".
  local limit="${STUCK_LIMIT_SECS:-300}" poll="${UNWEDGE_POLL_SECS:-20}"
  local deadline=$((SECONDS + ${UNWEDGE_WATCH_SECS:-1020}))
  local api="repos/${GITHUB_REPOSITORY}/actions/runs"
  # The jobs that write production, by the names the jobs API gives them; a deploy
  # that is not needed is listed as skipped under its caller's name.
  local backend='^trigger-build / trigger-deploy( / deploy)?$' web='^deploy-web( / deploy-production)?$'
  local links='^deploy-usercontent-worker$' run_ids run_id started

  trap 'echo "reaped=${UNWEDGE_REAPED}" >> "$GITHUB_OUTPUT"' EXIT

  while :; do
    run_ids="$(gh api "${api}?branch=master&status=waiting&per_page=100" --jq '.workflow_runs[].id')"
    for run_id in $run_ids; do
      # Not `|| _unwedge_run`: that would switch errexit off inside it.
      [[ " ${UNWEDGE_REAPED} " == *" ${run_id} "* ]] && continue
      _unwedge_run "$run_id"
    done
    # This run's own deploys can still get stuck until each has started, was
    # skipped, or can no longer start (mark-shipped is listed after all of them).
    started="$(gh api "${api}/${GITHUB_RUN_ID}/jobs?filter=latest&per_page=100" --jq "
      [.jobs[] | select(.status == \"in_progress\" or .status == \"completed\") | .name] as \$begun
      | any(\$begun[]; . == \"mark-shipped\")
        or all((\"${backend}\", \"${web}\", \"${links}\"); . as \$job | any(\$begun[]; test(\$job)))")"
    [[ "$started" == true ]] && break
    if ((SECONDS >= deadline)); then
      ci_warn "unwedge: this run's deploys had not all started after ${UNWEDGE_WATCH_SECS:-1020}s; the next merge looks again"
      break
    fi
    sleep "$poll"
  done

  ci_ok "deploy unwedge: OK (reaped: ${UNWEDGE_REAPED:-none})"
}

usage() {
  # The header comment, up to the line before `set -euo pipefail`.
  sed -n '2,/^set -euo pipefail$/p' "$0" | sed '$d' >&2
}

main() {
  local sub="${1:-}"
  shift || true
  case "$sub" in
    plan)   cmd_plan "$@" ;;
    stack)  _cmd_swarm_stack deploy "$@" ;;
    migrate) cmd_migrate "$@" ;;
    verify) _cmd_swarm_stack verify "$@" ;;
    smoke)  cmd_smoke "$@" ;;
    retag)  cmd_retag "$@" ;;
    notify) cmd_notify "$@" ;;
    failing-checks) cmd_failing_checks "$@" ;;
    keep-web-static) cmd_keep_web_static "$@" ;;
    served-commit) cmd_served_commit "$@" ;;
    web-smoke) cmd_web_smoke "$@" ;;
    freshness) cmd_freshness "$@" ;;
    verify-commit) cmd_verify_commit "$@" ;;
    verify-alert-rules) cmd_verify_alert_rules "$@" ;;
    changelog) cmd_changelog "$@" ;;
    unwedge) cmd_unwedge "$@" ;;
    *)
      echo "deploy.sh: unknown subcommand '${sub}'" >&2
      usage
      exit 2
      ;;
  esac
}

main "$@"
