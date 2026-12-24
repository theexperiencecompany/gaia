#!/usr/bin/env bash
# Block until every named Swarm service has finished rolling to the new task set.
#
# Usage: wait-swarm-convergence.sh <service> [service...]
# Env:   DEPLOY_CONVERGE_TIMEOUT (seconds, default 600)
#
# Why this is not a running-task count. Every app service deploys with
# `order: start-first`, so during a roll the OLD task stays desired-state=running
# until the new one is healthy. Counting "at least one running task" therefore
# reports success from the OLD task the instant `stack deploy` returns — before a
# single new task has started — and any later auto-rollback is never observed.
# At N replicas it is worse still: N-1 can be crash-looping and the count passes.
#
# Swarm's own answer is `UpdateStatus.State`: `updating` while the roll is in
# flight, `completed` once every task is replaced and healthy, `paused` or
# `rollback_*` when it failed. An empty value means the service was not touched
# by this deploy, which is also converged. Both axes are checked — the update
# state AND the declared replica count — because `completed` alone would pass a
# service someone had scaled to 0.
set -euo pipefail

[ "$#" -gt 0 ] || { echo "::error::no services given" >&2; exit 2; }

SERVICES=("$@")
TIMEOUT="${DEPLOY_CONVERGE_TIMEOUT:-600}"
DEADLINE=$(( $(date +%s) + TIMEOUT ))

PREFIX="gaia-prod_"

# Prints "<service>|<update state>|<declared replicas>" for every service. One call for all
# of them: each docker call opens its own SSH connection, and one per field took 40 s a round.
# An untouched service has no UpdateStatus (a bare .State errors on it), and a global-mode
# one has no replica count; both print empty.
read_services() {
  docker --context prod service inspect "${SERVICES[@]/#/$PREFIX}" \
    --format '{{.Spec.Name}}|{{if .UpdateStatus}}{{.UpdateStatus.State}}{{end}}|{{if .Spec.Mode.Replicated}}{{.Spec.Mode.Replicated.Replicas}}{{end}}'
}

echo "Waiting for ${SERVICES[*]} to converge (up to ${TIMEOUT}s)..."

while true; do
  pending=""
  status=""

  # No `|| true`: an empty state reads as "untouched", which is converged, so a failed
  # inspect (a tailnet blip, a misspelt service) would pass on the first poll.
  specs=$(read_services) || {
    echo "::error::cannot inspect ${SERVICES[*]} — an unreadable service is not a converged one" >&2
    exit 1
  }
  tasks=$(docker --context prod service ps "${SERVICES[@]/#/$PREFIX}" \
    --filter desired-state=running --format '{{.Name}} {{.CurrentState}}' 2>/dev/null || true)

  for svc in "${SERVICES[@]}"; do
    spec=$(grep -F "${PREFIX}${svc}|" <<< "$specs") || {
      echo "::error::cannot inspect ${PREFIX}${svc} — an unreadable service is not a converged one" >&2
      exit 1
    }
    IFS='|' read -r _ state want <<< "$spec"

    case "$state" in
      rollback_*|paused)
        echo "rolled_back=true" >> "${GITHUB_OUTPUT:-/dev/null}"
        echo "::error::gaia-prod_${svc} did not roll out (update state: ${state})"
        exit 1
        ;;
    esac

    running=$(grep -c "^${PREFIX}${svc}\.[^ ]* Running" <<< "$tasks" || true)

    status="${status}${svc}=${running}/${want:-?}(${state:-untouched}) "

    # `updating` is the only state that is still in flight. Everything else is
    # either done or already handled above.
    if [ "$state" = "updating" ] || { [ -n "$want" ] && [ "$running" -lt "$want" ]; }; then
      pending="${pending}${svc} "
    fi
  done

  if [ -z "$pending" ]; then
    echo "All app services converged (${status})"
    break
  fi

  now=$(date +%s)
  if [ "$now" -ge "$DEADLINE" ]; then
    echo "timed_out=true" >> "${GITHUB_OUTPUT:-/dev/null}"
    echo "::error::services did not converge within ${TIMEOUT}s (${status})"
    exit 1
  fi

  echo "  ... waiting (${status}$(( DEADLINE - now ))s remaining)"
  sleep 5
done
