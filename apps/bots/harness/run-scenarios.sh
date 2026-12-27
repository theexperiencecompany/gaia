#!/usr/bin/env bash
# Plays every scenario in scenarios/ against a running sim stack, one after another
# (they share the platform's bot queues), and fails if any scenario fails. Each
# scenario's transcript and bot log land in test-results/<name>.{jsonl,log}; the
# console gets its PASS/FAIL verdict and the failed assertions.
#
# --shard=<current>/<total> plays every <total>th scenario from the <current>th on, so CI
# can spread them over several stacks: neighbours in the sorted list tend to be the same kind
# of scenario and about as slow, so dealing them out keeps the shards even.
set -uo pipefail

cd "$(dirname "$0")" || exit 1
# The bot key the sim stack's API holds, when Infisical did not give both the same one.
# shellcheck source=scripts/ci/lib/fixture-env.sh
source ../../../scripts/ci/lib/fixture-env.sh

shard_current=1
shard_total=1
for arg in "$@"; do
  case "$arg" in
    --shard=*/*)
      shard_current="${arg#--shard=}"
      shard_current="${shard_current%/*}"
      shard_total="${arg#*/}"
      ;;
    *)
      echo "usage: run-scenarios.sh [--shard=<current>/<total>]" >&2
      exit 2
      ;;
  esac
done
if ! [[ "$shard_current" =~ ^[1-9][0-9]*$ && "$shard_total" =~ ^[1-9][0-9]*$ ]] ||
  ((shard_current > shard_total)); then
  echo "run-scenarios.sh: --shard must be <current>/<total> with 1 <= current <= total" >&2
  exit 2
fi

shopt -s nullglob
all=(scenarios/*.yaml)
if ((${#all[@]} == 0)); then
  echo "run-scenarios.sh: no scenarios in scenarios/" >&2
  exit 1
fi
# Timing-weighted LPT bin-packing across shards: alphabetical round-robin put all
# six slowest scheduler/sleep scenarios into shard 1/4 (~300s vs ~73s in shard 4/4).
selected="$(python3 - "$shard_current" "$shard_total" "${all[@]}" <<'PY'
import os, sys

part = int(sys.argv[1])
parts = int(sys.argv[2])
paths = sys.argv[3:]
# Measured seconds on CI runners after settleUntilPassed + 8s scheduler delays (default 15s for unlisted/new scenarios).
WEIGHTS = {
    "bot-stop-during-work": 55,
    "approval-yes-no": 35,
    "burst-during-work": 32,
    "bot-restart-during-work": 32,
    "side-question-during-lookup": 30,
    "side-question-during-work": 30,
    "approval-amend": 28,
    "tracked-todo-approval": 36,
    "approval-numbered": 26,
    "stop-during-subagent": 25,
    "platform-outage": 25,
    "bubble-splitting": 24,
    "reminder-delivery": 22,
    "message-during-reply": 20,
}
loads = [0] * parts
buckets = [[] for _ in range(parts)]
ranked = sorted(
    enumerate(paths),
    key=lambda item: (-WEIGHTS.get(os.path.basename(item[1]).removesuffix(".yaml"), 15), item[0]),
)
for _, path in ranked:
    name = os.path.basename(path).removesuffix(".yaml")
    w = WEIGHTS.get(name, 15)
    best = min(range(parts), key=lambda i: loads[i])
    buckets[best].append(path)
    loads[best] += w
for path in buckets[part - 1]:
    print(path)
PY
)"
mine=()
while IFS= read -r path; do
  if [ -n "$path" ]; then
    mine+=("$path")
  fi
done <<<"$selected"
echo "shard $shard_current/$shard_total: ${#mine[@]} of ${#all[@]} scenarios"
((${#mine[@]} > 0)) || exit 0

mkdir -p test-results
# Single tsx boot runs every scenario in this shard sequentially, saving ~4s/scenario startup.
pnpm tsx src/cli.ts run --out-dir test-results "${mine[@]}"
