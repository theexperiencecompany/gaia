#!/usr/bin/env bash
# Rebuild generated files in a commit hook and stage what changed: they belong to the commit.
#   scripts/dev/regenerate.sh <label> "<output path>..." -- <command...>
set -euo pipefail

label=$1
read -r -a outputs <<< "$2"
shift 3

"$@"
changed=()
status=$(git status --porcelain -- "${outputs[@]}")
while IFS= read -r line; do
  if [ -n "$line" ]; then changed+=("${line:3}"); fi
done <<< "$status"
if [ "${#changed[@]}" -eq 0 ]; then
  echo "$label: already in sync"
  exit 0
fi
printf '%s\n' "$label regenerated and staged:" "${changed[@]}"
git add -- "${changed[@]}"
