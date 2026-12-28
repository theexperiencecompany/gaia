#!/usr/bin/env bash
# The design lint on the staged files; on every file when a stylesheet they are judged by changed.
# A component's new look can also fail a file that uses it: ci:design reads them all, before a push.
#   scripts/dev/design-commit.sh <staged file>...
set -euo pipefail

code=()
for file in "$@"; do
  case "$file" in
    */styles/generated/*) ;; # only lists the files a route reaches
    *.css | .oxlintrc.json) exec pnpm run --silent quality:design ;;
    *) code+=("$file") ;;
  esac
done
if [ "${#code[@]}" -gt 0 ]; then
  exec node_modules/.bin/oxlint "${code[@]}"
fi
