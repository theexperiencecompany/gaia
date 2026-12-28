#!/usr/bin/env bash
# Checks every model, one per core at a time: the checker takes a list but works through it one
# by one, and its own worker threads cost more than they save on models this small. Each
# model's output prints whole when it ends; any that fails fails the check.
set -euo pipefail
cd "$(dirname "$0")"

check_model() {
  local out status=0
  out=$(node --import ./loader/register.mjs ./node_modules/tla/dist/cli.js "$1" -noGenerateSpecTE -workers 1 2>&1) || status=$?
  printf '%s\n' "$out"
  return "$status"
}
export -f check_model

# Largest models first (LPT) so slow state spaces start on idle cores instead of tail-straggling.
models=()
while IFS= read -r model; do
  models+=("$model")
done < <(ls -S -- */*.tla.ts 2>/dev/null)
[[ "${#models[@]}" -gt 0 ]] || { echo "no models under $PWD" >&2; exit 1; }
printf '%s\0' "${models[@]}" | xargs -0 -n 1 -P "$(getconf _NPROCESSORS_ONLN)" bash -c 'check_model "$1"' _
echo "formal-ts: ${#models[@]} models passed"
