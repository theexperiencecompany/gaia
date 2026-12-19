---
name: ci-to-green
description: >
  Take a red GAIA PR to green in one push: read every failing lane, fix in the order that
  stops one failure from masking another, prove each fix locally with the lane's own
  script (slow and sure, not a lookalike), then push once. Use when a PR has failing CI,
  mutation survivors or "no verdict" modules, regression-proof errors, red lint lanes, or
  when a combined/stacked branch was just merged onto a moved master.
---

# CI to green, in one push

Every push re-runs the whole pipeline, and one failure hides others. So: read
everything, fix in dependency order, verify each lane locally with the script CI runs,
push once.

## 1. Read the whole failure, once

```bash
mise ci:remote <PR#> --no-stack --verbose > /tmp/ci.txt   # every lane, survivor diffs, failing tests
grep -E "^FAIL|^PEND" /tmp/ci.txt
```

For a re-read after a push, use `mise ci:status <PR#>`: the compact JSON of only
the red lanes, their verdict findings and failing mutation modules. Never poll
`gh pr checks` / `gh run view` for it. A PR-watch notification is a task only when
it names a red required check or an unresolved thread; "all checks passed" and a
bot comment ping need no tool call.

Sort each failure into one bucket before touching code:

| Bucket | Examples | Fixed in |
|---|---|---|
| Failing tests | `test-python (unit-a)` | step 2 |
| Mutation | survivors, or a module that "reached no verdict" | step 3 |
| regression-proof | "cannot run on base", "ERRORED on base", "SKIPPED on base" | step 4 |
| Lint / static | mypy, ruff, ratchets, package-hygiene | step 5 |
| Not ours | new advisory, stale runner cache, timing flake | prove it (step 6) |

GitHub's API allows 5,000 calls an hour across all tools. Save output to files and
re-read them instead of re-querying.

## 2. Failing tests first: they cause the mutation errors

A mutation module with **"no verdict / mutmut produced no state"** almost always means its
mapped suite has a failing test: mutmut's stats run stops at the first failure and
grades nothing. Confirm from the shard log, then fix the tests:

```bash
gh run download <run-id> -p 'mutation-log-*' -D /tmp/mutlogs
grep -hE "^FAILED|failed to collect stats|AttributeError" /tmp/mutlogs/*/shard.log
```

Then run **every** test file the mutation lane maps, once, serially. It's ~70s for 268
files, and it catches each remaining blocker before a slow mutation run trips on it:

```bash
GAIA_PR_BASE=master python3 scripts/ci/mutation.py matrix > /tmp/matrix.json
python3 -c "import json;print('\n'.join(sorted({t for m in json.load(open('/tmp/matrix.json')) for t in m['testfiles']})))" > /tmp/tests.txt
cd apps/api && LOG_LEVEL=ERROR uv run pytest -p no:xdist -q $(cat /tmp/tests.txt)
```

After merging a branch onto a moved master, expect test fallout, not product bugs. A test
patches a function master renamed (`record_activity` → `record_run_finished`), stubs a
config shape master now writes into (`{}` → `{"configurable": {}}`), or pins an enum
order master extended. Fix the test to follow master.

## 3. Mutation survivors

Read them from the artifact, not by re-deriving mutmut:

```bash
mise mutation:survivors /tmp/mutlogs/mutation-log-2/shard.log        # or shard.verdict.json / a record dir
mise mutation:survivors /tmp/mutlogs/mutation-log-2/shard.log --json  # same, parseable
```

It prints every survivor's `file:line`, source line, one-line change, full diff,
mapped tests and a ready replay selector. Fix in this order:

1. **Missing assertion.** Assert the exact output (whole string, exact key, exact
   boundary). `in` checks let most mutants through. Freeze time with
   `@time_machine.travel(..., tick=False)` for `<=` vs `<` at "now".
2. **Redundant code.** When no input can tell the mutant apart, ask whether the line does
   anything. `x or "UTC"` in front of a parser that already defaults to UTC is dead: delete it.
3. **Provably equivalent.** Only when the value is never observed (e.g. a payload built
   only to measure `len()`, where a same-length key rename changes nothing), add
   `# pragma: no mutate — <why>` on that line.

## 4. regression-proof

It runs the PR's **newly marked** `@pytest.mark.regression` tests against the base app
and needs each one to FAIL there. An ERROR (import) or SKIP proves nothing. A test only
the unit slices own is proven on every push (lint-python's `regression-proof` check); one
that needs services, in the integration slice in the merge queue.

"cannot run on base — <file>: <error>" means the PR's test tree does not even collect
there: a conftest or test module imports a name only the head has (pytest exit 4/2). The
lane then reruns each test file alone, so only the tests under that file lose their proof
and every other one still reports. Make the named file import only what base has, or keep
the head-only import out of shared conftest/module scope; the tests that need it must still
fail by assertion.

- The test imports a **module** that doesn't exist on base, or tests a feature base
  doesn't have: the test is gap-fill, so remove the mark (`apps/api/tests/CLAUDE.md`).
- Only a **name** is new: read it as a module attribute inside the test (`todo_models.ExternalRef`).
  Rewrite by AST positions, not regex, so strings stay untouched.
- A new name used **at import time** (inside `parametrize`, a module constant, or a class
  attribute) still errors as an attribute. Move that case into its own test body.
- Once a file is unmarked, move its lane-only function-scope imports back to the top.

Verify locally. It diffs `base...HEAD`, so commit first:

```bash
bash scripts/ci/pytest.sh regression-proof --services false origin/master  # the PR check
cd apps/api && USE_REAL_SERVICES=1 bash ../../scripts/ci/pytest.sh regression-proof --services true origin/master
```

## 5. Prove mutation locally, slow and sure

The lane's own runner on only the modules that failed, one at a time. Detach it: a
harness-managed background job was killed mid-run (exit 144).

```bash
POSTGRES_URL=postgresql://postgres:postgres@localhost:5432/gaia_test REDIS_URL=redis://localhost:6479/0 \
USE_REAL_SERVICES=1 MUTATION_JOBS=1 MUTMUT_MAX_CHILDREN=4 \
nohup python3 scripts/ci/mutation.py local app/x.py app/y.py > /tmp/mut.out 2>&1 < /dev/null &
```

- For ONE module, skip the background job entirely: `mise mutation:one app/x.py`
  runs the same `local` path in the foreground and prints the survivors with their diffs.
- Watch `/tmp/mut.out` for `pass` / `SURVIVORS` / `ERROR`. Per-module logs are in
  `verify-logs/mutation/`; `mise mutation:survivors verify-logs/mutation/<module>.verdict.json`
  re-prints any of them.
- Contract-mapped modules refuse to run without `POSTGRES_URL` and `REDIS_URL`. That refusal
  is correct: without them every contract test would skip.
- The local run can find **more** survivors than CI reported. Trust it; it's the same
  engine over the same diff.

## 6. Lint last, in small batches

Only after the code stops moving. `plr-complexity` is a commit hook now, so a complexity
violation stops at `git commit`; `mypy-tests` runs at pre-push. To run both without the
rest: `mise run ratchets`. Otherwise run the exact CI lanes, a few at a time (13 lanes at
once ran out of memory on a 16 GB machine):

```bash
mise ci:local --only mypy,mypy-api,mypy-shared,mypy-voice-agent,ruff,custom-lints,lint-imports
mise ci:local --only suppression-hygiene,ignore-whys,ignore-staleness,typed-boundaries,plr-complexity
mise ci:local --only interrogate,xenon,file-size,observability-ratchet,wide-event-conformance,doc-comments
mise ci:local --only package-hygiene,deps        # after any JS dependency change
```

`--only` takes one comma-separated list; a second `--only` replaces the first.

**Prove "not ours" before dismissing a failure:**
- **Static error naming a symbol that exists and is unchanged from master:** the runner
  has a stale cache. Show the CI lane is green locally.
- **New audit advisory:** master's last run passed before it was published, and the PR
  touches no package files. Bump inside the PR if the user wants one CI run; it's still a
  dependency change, so verify type-check, tests and the audit.
- **A build that fails locally:** build the pre-change commit in a throwaway
  `git worktree` too. Identical failure there means it's this machine, not your change.
- **A test that's slow on CI and fast locally:** runner-load timing.

## 7. Push once

Commit each phase locally as it lands, then push everything at the end, so CI runs once.
Then `mise ci:remote <PR#>` to confirm.

## Environment traps (each cost a round)

- zsh doesn't word-split `$VAR`. Use `${=VAR}` or an array:
  `T=(${(f)"$(git diff --name-only)"})`.
- A stale venv (`No module named bubus`): `cd apps/api && uv sync --frozen --group backend --group dev`.
- A fresh worktree needs `mise trust` and `pnpm install` before hooks or `mise` tasks run.
- `git worktree add` fails when the branch name is already taken. Check it with
  `git ls-remote --heads origin <name>` first, and never chain `&& cd` after it: a failed add
  leaves you in the old tree.
- `git config rerere.enabled` is on: a merge can arrive pre-resolved from an older
  resolution. Read the result; don't trust the absence of conflict markers.
