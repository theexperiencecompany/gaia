# scripts/ci/ — one script per concept

**A new CI responsibility joins the script for its concept as a subcommand. It
never becomes a new file.** If nothing here fits, the responsibility is a new
concept — say so out loud and add one script, not one file per verb. The
directory used to hold ~40 scripts whose names were the only thing relating
them; the shape below is what keeps a reader able to find the code that runs a
lane without grepping the workflow first.

## Concept → script

| Concept | Script | Subcommands |
| --- | --- | --- |
| Where and how hard a job runs | `runner.py` | `cancel-superseded`, `rescope`, `parallel`, `run-job` |
| The service containers a suite talks to | `test-services.sh` | `up`, `prepare`, `down`, `exec`, `ports` |
| The real browsers a lane drives | `browser.sh` | `locate`, `install-chromium`, `install-playwright-chromium` |
| Running the Python suite | `pytest.sh` | `timings` and `slices` (the plan, `lib/test_slices.py`), `slice`, `flake-gate`, `regression-proof` |
| Is the suite strong enough | `mutation.py` | `matrix`, `plan`, `shard`, `module`, `batch`, `local`, `replay` |
| Which tests a diff can reach | `test_impact.py` | `record`, `select`, `fetch`, `selection-path`, `retry-scope` |
| What this PR changed | `changes.sh` | `base`, `base-rev`, `files`, `py-source`, `affected` |
| The self-host stack an end-to-end lane boots and drives | `selfhost.sh` | `prepare`, `prebuild`, `stub`, `up`, `postgres`, `journey`, `logs`, `e2e` |
| The sim stack (API, worker, web, LLM stub) a browser e2e lane boots and drives | `sim-stack.sh` | `up`, `space` |
| Standing dependency, pin, secret and SAST gates | `audit.sh` | `pnpm`, `pip`, `playwright-pin`, `model-pin`, `alert-rule-tools`, `db-tools`, `ratchet`, `evlog`, `uv-lock`, `secrets`, `semgrep` |
| The PostHog project: the event catalog contract, the CSP soak its violation reports measure, and real visitors' page speed, and the "What stopped you?" totals | `analytics.py` | `check`, `sync-actions`, `sync-loop-alert`, `csp-soak`, `page-speed`, `why-left` |
| Is the production database doing more work than it did | `database.py` | `slow-queries` |
| Turning a run's output into a verdict | `verdict.py` | `emit`, `consolidate`, `dir`, `check-ownership`, `pytest-verdict`, `regression-proof-scope`, `regression-proof-select`, `regression-proof-verdict`, `check`, `sarif`, `post-statuses`, `reuse-plan`, `passed-jobs`, `queue-verified`, `flaky-tests`, `flaky-issues` |
| Publishing what a green master produced | `release.sh` | `mirror-semgrep`, `image-tag`, `image`, `published`, `promote-latest`, `dispatch-cli-publish`, `cli-release-images`, `pin-selfhost-release`, `cli-beta-release`, `selfhost-bots-arm64`, `selfhost-bots-manifest`, `connect-cross-check`, `connect-binaries`, `selfhost-bundle`, `disable-cf-builds` |
| The release-metadata guards | `release.mjs` | `validate-manifest`, `verify-cli` |
| Shipping to production | `deploy.sh` | `plan`, `stack`, `migrate`, `verify`, `smoke`, `web-smoke`, `retag`, `notify`, `failing-checks`, `keep-web-static`, `served-commit`, `verify-commit`, `changelog`, `unwedge` |
| What search engines see of, and are told about, the live marketing site, and whether its pages come from the edge cache | `smoke-web.sh` | `audit`, `squirrel`, `tighten`, `edge-cache`, `indexnow` |
| Did the merge queue or a deploy get slower | `speed.py` | `check` |
| The ratchet baselines, which only shrink | `baselines.py` | `growth` |
| The declared PR label set | `pr.py` | `sync-labels` |

`.py` concepts decide (parse API results, route, pack, classify); `.sh`
concepts orchestrate (containers, polling, ordered commands) — "Bash for glue,
Python for logic" below says where the line sits.

Release and deploy are two concepts, not one: `release.sh` publishes artifacts
(image tags, `:latest`, the CLI on npm); `deploy.sh` puts them on the Swarm.

A backend deploy runs in this order, and each step must succeed before the next:
`deploy.sh migrate` runs the release's data migrations (`apps/api/scripts/post_deploy.py`)
as a one-off Swarm job of the image about to roll, with the backend's environment,
secrets, networks and working directory copied from its live task template; then
`deploy.sh stack` rolls the services; then convergence, `verify-commit`, the
`:latest` retag, and `deploy.sh smoke`, which reads prod as an anonymous visitor
(`lib/prod_smoke.py` over `lib/prod-smoke-targets.toml`) and alerts on a failure without
changing production: rolling back stays a person's call. No API or
worker of a release ever serves before its migrations finished. The previous release
keeps serving while the job runs, so a migration that moves a field leaves it reading
that field's default for those minutes, so a migration that moves a field is
expand/contract: the expand copies and keeps the old field, and the contract step that drops
it runs a release later. Self-host gets the same order from the
`migrate` service in `packages/cli/selfhost/docker-compose.selfhost.yml`, which the API
and worker wait on; Render runs it as their `preDeployCommand`.

`baselines/` holds the ratchet files for the gates that landed on a tree
that already violated them (`checks.mjs api-schema-types`,
`api-client-imports`, and `smoke-web.sh squirrel`'s per-page findings). Each line is one known violation, each file has a header
saying what would remove it, and the gate fails on anything NOT listed while
reporting a line that no longer matches as merely removable — so a baseline can
be emptied without reddening the PR that empties it.

Growing one is the founder's call, never the author's. `baselines.py growth`
(the `baseline-growth` check in lint-node, on a PR and in the merge queue)
fails a change that adds an entry to any of these files, to
`tools/lints/*_baseline.txt` or `apps/api/tests/meta/*_baseline.txt`, or to a
module-level `*ALLOWLIST*` literal in `tools/lints/*.py` — or that loosens a
bound one records (a squirrel `score:` floor lowered, an allowlist count
raised). The one way through is a comment written in the same change directly
above the entry, or above the run of entries it opens:
`# growth approved by <github-login> on YYYY-MM-DD: <reason>`. An approval
already on the base approves nothing new, a renewed `deferred-until=` is not
growth, and a new gate's seed file is not growth. Write that line only when
the founder has approved the growth in so many words.

`lib/` holds what the entrypoints share or delegate to: `output_findings.py`
(what a tool printed, read back as findings at file:line — pytest, vitest,
Playwright, ty, tsc, ruff, biome, the lints, workflow annotations — behind
`verdict.py check` and `collect`), `test_slices.py` (the slice definitions and
each run's packing of the pooled ones), `base_imports.py` (which of a PR's test
files can load on its base, for the regression proof), `only_checks.py` (the checks a run is limited
to, ci.yml's `only`), `github.py` (the one
GitHub REST client `runner.py`, `verdict.py` and `test_impact.py` call the API
through — retries, timeouts, and a raised `GitHubError` instead of an empty
answer; a caller with a safe fallback catches it at the call site), `log.sh` (the log
convention),
`webhook.sh` (`post_webhook`, the one Discord/Slack webhook sender: `deploy.sh
notify` sources it and `lib/slack.py` runs it through bash),
`slack.py` (`post`, how a Python entrypoint reaches `webhook.sh`), `ci_speed.py` (which steps
got slower than their recent runs or passed a fixed limit, and the issue and Slack text behind
`speed.py`),
`csp_soak.py` (the CSP soak's header classification, HogQL query and Slack
message behind `analytics.py csp-soak`, kept out of the catalog checks' file),
`page_speed.py` (the load-time query, thresholds and Slack message behind
`analytics.py page-speed`), `edge_cache.py` (the live-page reads behind
`smoke-web.sh edge-cache`),
`pinned-release.sh` (`fetch_verified`, the one download of a pinned release:
checked against its digest and fetched again up to `DOWNLOAD_ATTEMPTS` times),
`service-images.sh` (the digest-pinned test-service images),
`image-repos.sh` (the GHCR repo per image group), `explicit-file-list.mjs` (the
`CHANGED_FILES` contract), `checks-commands.mjs` (every `checks.mjs`
subcommand but `bot-handles`; the entry loads it only once node_modules is
installed and otherwise names the install command, so a fresh worktree gets one
line instead of a module-resolution stack), `bots-facts.mjs` + `evlog-map-bots.mjs` (the bots
observability scanner behind `checks.mjs evlog-map-bots`),
`api-contract.mjs` (the twin/boundary detector behind `checks.mjs
api-schema-types` and `api-client-imports` — pure functions over a file's
source text plus openapi.json, with the file list, baselines and reporting
left in checks-commands.mjs), `heroui-usage.mjs` (the HeroUI rules behind `checks.mjs heroui-style-overrides` and `heroui-usage`, on one parse and binding table), `doc-comments.mjs` (the JSDoc/line-comment content gate
behind `checks.mjs doc-comments`), `duplication.mjs` (the jscpd scan behind `checks.mjs duplication`), `generated-artifacts.mjs` (the
regenerate-and-diff gates behind `checks.mjs api-schema`, `analytics-catalog`,
`cli-config-schema`, `deploy-templates`, `link-constants` and `openui-prompts`), `deploy_templates.py` (the Coolify and
Render template generator behind `checks.mjs deploy-templates`; Python for
PyYAML, run through the apps/api environment), `prod_smoke.py` (the anonymous
post-deploy read of production behind `deploy.sh smoke`: retries, the hard/soft
classification, the rate-limit burst sized from the API's `ANONYMOUS_VIEWER_PER_MINUTE`;
`web-smoke` reads the website the same way after its own deploy, from `web-smoke-targets.toml`; its targets are `prod-smoke-targets.toml`, one line each, held to `apps/api/openapi.json`
by `tests/test_prod_smoke_contract.py`), `seo_audit.py` (the sitemap
crawler behind `smoke-web.sh audit`), `squirrel.py` (the pages a squirrelscan run
audits, the one ignore list of squirrel's own bugs, and the per-page, per-check,
per-item baseline in `baselines/squirrel-live.txt`, read
from squirrel's own crawl database behind `smoke-web.sh squirrel`),
`indexnow.py` (the changed-page submitter behind
`smoke-web.sh indexnow`, which reuses `seo_audit.py`'s sitemap reader) and
`mutation_matrix.py` (the AST detector behind `mutation.py matrix`),
`mutation_gap.py` (the executable-line detector behind the no-covering-test
verdict) and `mutation_report.py` (the grouped human report, the shard's
`shard.verdict.json` replay artifact, the `verdict.py emit` call that reports
each mutated module to the gate, and the `survivors` view behind
`mutation.py survivors`; `mutation.py replay` and `mutation.py survivors` are
the two engines it drives).

The mutation lane produces TWO artifacts on purpose. `shard.verdict.json` sits
beside `shard.log` and carries every survivor with its mutant id, resolved line
and full diff — the only thing `replay` can reproduce a survivor from, and
deliberately NOT under `verify-logs/verdicts/`, because `verdict.py consolidate`
reads every JSON in that tree as a lane verdict and indexes `doc["lane"]`: a
foreign shape there does not degrade, it crashes the gate. The lane verdicts
themselves are written only by `verdict.py emit`, one per module, lane
`mutation/<module path>`.

A survivor is read back through `mutation.py survivors <shard.verdict.json |
record dir | shard.log> [--json]` (`mise mutation:survivors`), never by parsing
`shard.log` or mutmut's own state. `mutation.py local [module…]`
(`mise mutation:one`, and the pre-push hook) runs the changed modules on this
machine, writes each record to `verify-logs/mutation/<module>.verdict.json`, and
prints that view on failure — the local proof step, with no lane and nothing
to poll.

`local` mutates up to 20 modules in one process (`mutation.py batch`), because
nearly all of a module's time on a laptop is not its mutants: the app import
(~17 s) and the passes over the mapped tests. Each module's mutants still meet
only its own mapped tests (`mutmut_covering_tests.keep_mapped_tests`): one a
neighbour's test kills would survive in the lane. A batch only ever says pass,
survivors, gap or nothing to mutate; anything else (a timeout, a crash) and any
module whose tests fail on the unmutated code goes to a run of its own through
`shard`, which decides. A clean module leaves a `LineProof` in
`<git-common-dir>/gaia-mutation-local`, under the same `proof_key()` as the
lane's proofs, so no worktree mutates it again until it changes. The queue never
reads those: a laptop's word is not a proof there.

What the lane mutates has two owners, both measured on #1853 (116
mutation-driven commits: the 4 real bugs were all decision logic) and approved
by the founder in that narrow form. Modules: `mutation_matrix.exclusion`, read
by `plan`, `local` and a `module` run that derives its own scope, skips `app/scripts/migrate_*` and `backfill_*`
(one-shot data migrations; every other operator script, such as deleting a
user, stays mutated; `apps/api/scripts/` is outside `app/` and never reached the lane),
`app/db/migrations/` (Alembic loads them by path; the schema contract tests run every
upgrade and downgrade), a skill's `templates/` (example code the agent copies; both
approved 2026-12-09) and declarative modules — every top-level statement an import, docstring, enum
or assignment with no branch, comprehension or lambda (prompt text, constants;
an enum member is held to the same assignment rule).
Mutants: `mutation_classify.py` grades a survivor inside a call on the logger
imported from `shared.py.wide_events` (`log.set`/`set_ns`/`audit` or a level)
LOGGING, except a `log.set` that writes a field code reads back through
`log.get()` (`_READ_BACK_FIELDS`, checked against `apps/api/app` and
`libs/shared/py` by a test) or a `**` splat. Everything else is mutated as before.

Shards are sized by estimated cost, not by module count. The detector stamps
each module with `mutants`, its count of mutable AST nodes inside functions on
the changed lines (rank correlation 0.92 with mutmut's real count on PR #1799).
A module's `cost` is `20 s + mutants x 0.30 s` in the unit pool. In services it is
`20 s + 2 x pass + mutants x 0.07 x pass`, where `pass = 30 s + 6 s x test files`
is one run of the module's whole mapped suite: mutmut runs it twice before any
mutant (stats, then clean), and each mutant re-runs a slice of it. The clean
run and the forced fail after it take only the tests the stats run saw reach a mutant
(`scripts/test/mutmut_covering_tests.py`), so two passes is the upper bound. Both the
stats and the clean run fork the suite's own workers (`tests/_harness/forks.py`), one per
mutant worker, so the formula now over-estimates; refit it from a queue run's durations. The flat unit
formula had under-estimated services modules 4-7x (batch 55, run 50710729247:
shards 8/9 and 9/9 took 25 min against a 420 s budget; `repositories/todos.py`
took 689 s, estimated 34). The services fit sits at 0.65-1.2x the five
modules measured whole, and over-estimates the rest on purpose. A split part
pays those two passes again, so `ModuleWork.setup_seconds` (not a flat 20 s)
is what `split` charges each part, and a part's capacity is at least its
setup's worth of mutants, so a module whose setup nears the budget is not cut
into setup-only parts. `plan` picks the shard COUNT
from the cost: each pool gets the fewest shards whose packing keeps every shard
within `SHARD_BUDGET_SECONDS` (200), a module over it split into parts.
200 s plus a shard's setup keeps multi-module mutation runs around ~3 min across
parallel shards instead of tail-straggling behind the rest of the merge queue, and it sits well under the deadline
on purpose: no static feature predicts the slow modules (`message_breaks.py`, 96
mutants, took 245 s on one run and 563 s on the next), and replaying both #1799
runs' measured durations kept the worst 600 s shard at 1133 s. Measured beats
estimated: each shard uploads `mutation-durations-N` (`shard.durations.json`,
the seconds every started module took), `detect` runs `mutation.py history` to
download those from the five newest completed runs on `gitea-mq/` batch branches, and `plan` costs a
measured module at its newest measurement, falling back to the estimate. A
changed line an earlier run already proved clean is not mutated again (on a manual run its own branch's earlier manual runs count too; a batch the queue rebuilds after an ejection, or a PR re-shipped after a fix, skips what an earlier batch proved): the same artifact
carries `shard.proofs.json`, a `LineProof` per module or piece that passed. It
holds the lines it mutated, the changed lines its survivors were judged against,
and `ModuleWork.proof_key()` (a hash of the module, its mapped tests and the
conftests above them, the shared test catalog, `uv.lock` and the mutation
engine). `plan` takes the proven lines away before it costs and splits a module,
and drops the module when none is left. Proofs are per line, not per piece,
because pieces are cut from measured speeds and the next plan cuts elsewhere. A
proof counts only while every changed line is among those it was judged against:
a mutant is made by the line it starts on and judged by the line that differs, so
once the diff grows an old "clean" may hide a survivor. `plan`
re-publishes the proofs it used as `mutation-durations-reused`, so none ages out
of the five-run window. Before proofs, #2232's 513 modules (about 10 hours of
mutation) re-ran in full on every push; kept only per whole module, the 56 split
modules of the Tasks landing (17 of 21 shard hours, one run holds 11) started
from zero on every run and could never finish. A
plan is never topped up to fill a wave: on GitHub-hosted runners every shard
paid ~70-160 s of checkout and install (a 3-shard run spent 377 s of setup on
71 s of mutants). A plan above `MAX_SHARDS` (24, far under GitHub's 256-job
matrix limit) is cut back to it, and the plan warns for each shard over budget.
`max-parallel` is `MAX_SHARDS` too (`MUTATION_WAVE`), so every shard starts at
once on the Team plan's 60 hosted jobs. Spare shards go to the pool with the most cost per
shard, and inside a pool the costliest module goes first onto the cheapest shard.
Each module's mutmut cap is 3x its cost, never under 720 s and never past the
deadline less wrap-up. `shard` also keeps a deadline, `SHARD_DEADLINE_SECONDS` (1680, under the
30-minute step timeout). Caps shrink to fit the time left, and a module the
deadline has no room for gets a `timed_out` verdict with no run. So the step
timeout can no longer kill a shard before it reports. Memory is capped the same
way: on Linux mutmut gets an `RLIMIT_DATA` of `MUTANT_MEMORY_SHARE` (80%) of the
shard's cgroup limit (else RAM) split over itself and its workers, inherited by
every forked mutant. A mutant that loops while a test fake grows then dies of
`MemoryError`, or as a segfault (counted as detected on Linux beside real verdicts,
and named in the verdict's reason). Before the cap, `conversation/step.py` went
from 1.1 GB to 8 GB in 50 s and the OOM killer took the whole hosted runner,
which GitHub reports as "the runner has received a shutdown signal". The constants were fitted
to PR #1799 (runs 43665639573 and 43677307541), where packing by count left shard 3/6 with 54
modules and a 30-minute timeout. The same run stopped
`repositories/conversations.py` and `conversation/mongo_log.py` (both since replaced) at the fixed
720 s cap with 452/519 and 383/521 mutants graded. Refit them from a later
run's `shard.log` phases when the lane's machines or worker counts change.

A module estimated over the budget is SPLIT, not given a bigger cap: `plan`
cuts its changed lines, in order, into the fewest runs of about equal mutants
whose parts each fit the budget (the detector's `mutant_lines` gives the count
per line; a line is never cut, so one huge line stays whole). Each part is a
`ModuleWork` with `scope` (the lines it mutates, `MUTMUT_CHANGED_RANGES`) and
`part` `i/k`, and packs like a module. mutmut keeps a mutant by the line it
starts on, so the parts' mutants are disjoint and together the module's. A
part's survivors are still classified against the module's full `ranges`. Each
part emits its own lane, `mutation/<module>/part-i-of-k`, and the whole module
has none: the gate's conjunction of those lanes is the module's verdict, so it
passes only if every part ran and passed, a timed-out part is red, a part whose
shard died is red through that shard's lane, and the survivors are the union of
the part lanes'. `shard.durations.json` keys a part by its label
(`<module> (part i/k)`), and `history` turns a run that measured every part of
a split back into one module duration (the sum, less the overhead the extra
parts paid); a run that measured only some parts, or only the lines an earlier run
left, measured nothing. Every part
pays mutmut's stats and clean-test passes again, which is far more than the
20 s overhead for a big module (`conversations.py`'s stats pass alone took
262 s), so the next plan's measured cost corrects a split the estimate got wrong.
A part that passed proves its own `scope` and nothing else, so what is left of the
module is mutated by the next run however that one cuts it.

The services pool used to pin `--max-children 1`: the suite isolates Redis DBs,
Mongo and Postgres databases per `PYTEST_XDIST_WORKER` (`tests/helpers.py`
`worker_*`), mutmut forks children without one, so every child was `gw0` and a
child's teardown flushed another's keys. `scripts/test/mutmut_worker_slot.py`
(loaded with `-p` into every mutant child) gives each child the lowest free
slot under `MUTMUT_WORKER_SLOT_DIR` with a POSIX lock the kernel drops when the
child exits, and sets `PYTEST_XDIST_WORKER=gw<slot>`; mutmut never runs more
than `MUTMUT_MAX_CHILDREN` at once, so a slot is always free and none free
stops the run. Measured on the Postgres branch, `device_tokens.py` (42 mutants,
two contract files): mutant phase 21 s at 1 worker, 8 s at 8 (8 distinct
`..._pgrepo_..._gw0..gw7` databases created), same 42/42 killed; each child
pays ~1 s to open its migrated database. A test module that computes a name
from `PYTEST_XDIST_WORKER` at import time is frozen in the parent before the
fork, so read it inside the test or fixture.

`MUTMUT_CAP_SECONDS` set by the operator (`MUTMUT_CAP_SECONDS=14400 mise
mutation:one app/x.py`) replaces every derived cap, and the shard deadline
becomes the modules' caps summed, so a module can run to the end locally. A
value that is not a positive whole number stops the run before any module.

The bots scanner and the three `mutation_*.py` modules live in `lib/` rather
than inline because they are large bodies with their own tests and a second
consumer: inlining the 1000-line bots scanner
would push `checks.mjs` past the 1200-line hard cap `checks.mjs file-sizes`
itself enforces, `mutation_matrix.py` is imported directly by
`scripts/test/mutation-sweep.sh` and by `tests/test_mutation_matrix.py`, and
`mutation_report.py` is read back by `mutation.py replay` long after the run
that wrote it. A
`lib/` module is never an entrypoint — every one of them is reached through its
concept's script.

`wide-event-conformance/` is the one directory that is not a single script, and
deliberately so: it is a multi-file tool, not a responsibility that could be a
subcommand. `contract.json` is the cross-runtime contract data, and `run.py`
drives two separate runtimes through `emit_python.py` and `emit_typescript.ts`
to diff what they actually print. Folding an entry point into `checks.mjs` would
leave the other three files behind and hide where the tool really lives.

## regression-proof: what counts as proof on base

`pytest.sh regression-proof` runs this diff's new `@pytest.mark.regression`
tests in a worktree of the base, with the PR's test tree copied over, and
`verdict.py regression-proof-verdict` requires each to FAIL there. PASSED,
SKIPPED and ERRORED (never reached its assertions) are rejected, and so is a
test module that cannot be collected: the verdict says `cannot run on base —
<file>: <first error line>` at that file's line.

**Base lacking the product code a test is for is a failure on base; base lacking
only a test helper is not.** So a test counts as FAILING when its own module, or
its setup, needs a name or a module that the PR's sources define and base's do
not. `lib/base_imports.py` decides that from the imports in the two checkouts
(`--head-repo`, `--base-repo`), not from the error text alone: a module that
needs new test support counts only for the product code behind that support. The
importable roots are the uv workspace members' setuptools `where`, so `apps/api`,
`libs` (`shared.py.…`) and any later member count alike. A syntax error, a missing
third-party package or a name nobody defines stays rejected. The verdict names
each one: `<file> fails on base: imports X, which this PR adds`.

**A conftest or a factory that needs such code excuses no test.** It would stop
pytest before the first test under it, so base's own version stands in for that
file, with whatever that version imports (`verdict.py
regression-proof-base-support` lists them). A conftest base does not have is left
out. The tests under it then run and are judged like any other.

When every selected module imports, the lane is one pytest start. When one does
not, a collect-only start finds which do and one more runs those. Only where a
conftest stops even that is each test file run alone, so it voids only the tests
under it. All outcomes land in one verdict. `--services false` (in
verify-contracts) and `--services true` (in the integration slice) share this one
path. The selection runs first, with the main venv's python; the base's own venv
(when `uv.lock` differs) is synced only once a regression test is selected, and
a selected `integration/render` test also gets that venv's Playwright Chromium
(`browser.sh install-playwright-chromium`).

## Bash for glue, Python for logic

A concept's script is bash when it orchestrates: starts containers, polls,
runs commands in order (`test-services.sh`, `browser.sh`, `deploy.sh`). It is
Python when it decides: parses JSON or API results, branches on them, packs or
classifies (`mutation.py`, `verdict.py`, `test_impact.py`, `analytics.py`). The
line is crossed the moment a bash script grows `python3 -c` blocks passing JSON
through environment variables, or greps a log for a verdict: that is a Python
script written in two languages, and its failures read as passes. The mutation
lane was exactly that (inline snippets, verdicts grepped from mutmut's output)
until it was rewritten as `mutation.py`.

A Python entrypoint here is stdlib-only (or declares its few dependencies as
inline script metadata, as `verdict.py` does), `#!/usr/bin/env python3`, fully typed,
and dispatches `sys.argv[1]` into `cmd_<sub>` functions like `verdict.py`. It
imports its `lib/` modules as `from lib import x` (the script's directory is on
`sys.path`) instead of shelling out to them, so data crosses as dataclasses, and
every external call that can fail either raises or is checked. The
`types-tooling` check (`ci:types`) holds `scripts/ci` to the same strict ty rules as
the apps.

## Conventions every bash script here follows

- `#!/usr/bin/env bash`, then a header comment listing the subcommands and the
  env contract, then `set -euo pipefail`.
- `# shellcheck source=…` + `source "$(dirname "$0")/lib/log.sh"`.
- One `cmd_<sub>` function per subcommand. Nothing runs at source time.
- A `main` with a `case "${1:-}"` dispatch that prints the usage and exits 2 on
  an unknown subcommand.
- Fail loud. Never `2>/dev/null || echo ""` in detection code: a swallowed
  error yields an empty list, every lane skips, and the gate goes green on an
  unchecked PR. The same goes for `while read …; done < <(cmd)` and
  `for x in $(cmd)`: neither sees `cmd`'s exit status, so capture into a
  variable first (`out="$(cmd)"`, which `set -e` does check) and iterate that.
  A failed `git diff` read this way once skipped regression-proof green.
- A job's scratch (selections, JUnit reports, pytest caches) lives under
  `$RUNNER_TEMP`, which is per-job, or is removed before the run that writes
  it, so a local run never reads what an earlier one left.
- An array that may be empty is expanded `${arr[@]+"${arr[@]}"}`, never
  `"${arr[@]}"`. macOS runners are bash 3.2, where expanding an empty array
  under `set -u` is itself an "unbound variable" error — bash only stopped
  treating that as unset in 4.4. These scripts reach a mac: the desktop build
  runs `setup-node-pnpm` there. The plain form broke
  `Package desktop (mac)` on every run for two days while every Linux lane
  (bash 5) stayed green, which is exactly how long it takes to notice.
- The log convention, via `lib/log.sh`: raw tool output inside
  `ci_group`/`ci_endgroup`, and the LAST line a one-line verdict (`ci_ok`).
  Test steps are the exception — a traceback must be readable uncollapsed.
- A GATED lane says that same last line through the verdict contract instead:
  `ci_verdict` / `ci_verdict_die`, which are one-line wrappers over
  `verdict.py emit`. See "The verdict contract" below.

## The verdict contract

`verdict.py` was `report.py`: same concept, renamed when it grew the two
subcommands that make the concept enforceable. It is the ONLY producer of a
lane's verdict, and every gated lane goes through it.

The measured problem: a lane's verdict was the last ~100 lines of a 20k-190k
line log, which is unreadable until the whole run completes. Whether a lane
emitted an `::error file=,line=` annotation at all was per-lane folklore —
`python-static` did, `test-python` and `regression-proof` did not, so a red
test slice showed nothing on the PR's Files tab. And the gate printed
`failure` for a lane that had merely run out of clock, sending readers to hunt
a finding nobody had written. Triaging one red lane cost a dozen commands.

`verdict.py emit` writes all of it from one call — the JSON, the annotations,
the step-summary block, the one-line human verdict — so a lane cannot ship
three quarters of a verdict:

```json
{"lane": "test-python/unit-a", "status": "pass|fail|skip|timed_out|error",
 "summary": "<one line a human reads first>",
 "findings": [{"file": "<repo-relative>", "line": 1, "message": "…", "detail": "…"}],
 "advice": ["<actionable sentence>"]}
```

Files land in `<dir>/<lane>.json`, where `<dir>` is `$GAIA_VERDICT_DIR` if set,
else `$RUNNER_TEMP/verdicts` on a runner, else `verify-logs/verdicts` in a
checkout (gitignored). **Never the checkout on CI**: a job uploads a
DIRECTORY, so anything else running in it that writes a verdict rides along:
run 34586506166's gate table carried `mutation/app/does_not_exist.py`, a
fixture path from an end-to-end test that `test-harness-tools` had just run.
`RUNNER_TEMP` is per-job and GitHub wipes it, which fixes the first by
construction; `verdict.py check-ownership`, which the composite runs BEFORE the
upload, fixes the second by failing the step with `::error file=` at the stray
file. A verdict belongs to a job when its lane is the job's `family` (default:
its `lane`) or sits under `<family>/` — the mutation shards pass
`family: mutation`, since mutation.py writes per MODULE rather than per shard.

**A script that needs that path reads `verdict.py dir`; it never re-derives it.**
A bash `${GAIA_VERDICT_DIR:-$REPO_ROOT/verify-logs/verdicts}` looks equivalent
and is not — it has no `RUNNER_TEMP` rung, so on a runner it names the checkout
while the composite uploads from the runner's temp dir, and every verdict
written through it misses the gate without a single error.

A lane id may name a sub-unit — `test-python/unit-a`, `mutation/<module>` — and
the slash is a real directory, so one matrix's shards write side by side.

Every job in a `quality-gate` `needs:` list ends with the
`./.github/actions/upload-verdict` composite under `if: always()`. It uploads
`verdict-<job>`, and fills in a bare status-derived verdict for a lane that has
not adopted the contract yet (`--only-if-missing`, which matches by lane id
across the whole tree rather than by file name, so a lane that DID report keeps
its own findings even when it named the file differently). Adopting a lane is
therefore a strict improvement, not a prerequisite. The gate downloads every
`verdict-*` and runs `verdict.py consolidate` with
`--expect "<job>[@<family>]=<job result>,…"` covering exactly its `needs:` list.

**A grouped job's checks are nx tasks, and each still reports on its own.**
Every check is an nx target whose `metadata.ci` names its ci.yml job, its status
(`check`, `area`) and, when it is not every event's, its `events`/`branch`
(tools/ci/project.json for the repo-wide checks, the code projects' targets for
`api:type-check`, `desktop:build`, …). detect publishes each job's affected tasks
(`job_tasks`); `runner.py run-job <job>` runs them through `nx_affected.run`: a
`parallelism: false` target (it rewrites tracked files) first and alone, targets whose
`metadata.ci` names the same `shares` (the database gates all take the job's one
test-services lane) one after another beside everything else, the
build chains (a target with `dependsOn`) in one `nx run-many` so a shared
dependency builds once, and every other check on its own, in parallel: its
command straight from the project graph when it is one shell command (starting nx
costs ~3 s of CPU), else `nx run`. A failed check's status is posted (`post-statuses --check`) the
moment its last task ends, so a red lint check shows while a slower one is still running,
and its output prints in its own log group; a pass posts nothing.
`verdict.py post-statuses --job <job>` at the end posts every failure run-job did
not (a step's check, a post that did not land), writes a `<job>/<check>` verdict
for each failed check from its output (file:line, paths prefixed by the target's
`cwd`), writes every check's outcome to `--record` (uploaded as `ci-checks-<job>`
on a PR run; `reuse-plan` reads `passed` and `reused` from it on the next push)
and fails the job: a task detect planned that has no result is a failure, never a skip. The
`tools/nx-ci-status` plugin's `postTasksExecution` hands the run-many tasks'
results back; it fires once per run, which is why only build chains share one.
An action check (semgrep, trivy) or a step check (the PostHog ones)
is a target with `runner` `action`/`step`; its step's outcome reaches
post-statuses as `--step <check>=<outcome>`.

**A step check is readable the moment it fails, not when its job ends.** A
check step's shell is `python3 scripts/ci/verdict.py check -- bash -e {0}`
(`bash --noprofile --norc -eo pipefail {0}` where the step wants pipefail): the
step body is unchanged, its output streams as before, and when it exits
non-zero `check` writes `<job>/<step id>` from what it printed — every
file:line it names, else its first error lines — unless the step wrote its own.
Any failing verdict also sets `GAIA_VERDICT_PENDING=1` in the job's env, and
the step after every check is the `upload-verdict` composite with
`partial: "true"` under `if: always() && env.GAIA_VERDICT_PENDING == '1'`
(one YAML alias, `*upload-verdict-so-far`): it overwrites the job's artifact
with what is there so far and clears the flag. Artifacts are readable mid-run
and job logs are not, so `mise ci:remote` prints the finding under the still
running job. A step that is not a check (a setup) keeps its plain shell: `check` reads its command's output to EOF, so a
command that leaves a child holding stdout would hold the step open. Scanners
that are actions (semgrep) cannot take a shell, so the step after
them is `verdict.py sarif` over the report they wrote. The gate writes its own
`quality-gate` verdict too — one finding per lane that did not pass.

A job that CANNOT report says so: the composite is a path in the checked-out
tree, so a job with no checkout, or one pinned to another revision, is declared
`<job>@result-only=…`. It is still enforced on its job result; it just has no
artifact to wait for. Declaring is the point — silence from an UNDECLARED lane
stays a failure. The same constraint is why a composite must
never read `matrix`, `needs`, `strategy` or `job`: it has none of those
contexts, and the runner rejects the whole action at parse time on every job
that uses it. Anything matrix-dependent is an input the caller fills. Both
rules are enforced by `scripts/ci/tests/test_composite_actions.py`, which reads
every `.github/actions/*/action.yml` — including expressions inside an input's
`description`, which are template-parsed exactly like a step's and are how this
first shipped broken.

A lane may report as a FAMILY of sub-units — `test-python` as one verdict per
slice (`test-python/unit-a`), `test-mutation` as one per mutated MODULE
(`mutation/<module>`, plus `mutation/shard-<n>`) — and the family is satisfied
by its members, because how many members exist is decided at runtime by the
matrix or by `mutation.py plan`. Where the job name and the family differ, the
`--expect` entry says so: `test-mutation@mutation=${{ … }}`. A family with NO
members is still `NO VERDICT`, reported under the job name.

Satisfied by its members means ALL of them where the planner knows how many:
`*<n>` carries that count into the entry
(`test-mutation@mutation*${{ needs.test-mutation-plan.outputs.count }}`), and a
member is a DIRECT child of the family — `mutation/shard-3`, not the many
`mutation/<module>` lanes that shard writes. Without it a shard killed before
its `if: always()` upload (the job cap, a superseded run) is spoken for by the
shard beside it, and the modules it was carrying go unmutated behind a green
gate. For the same reason the job RESULT is cross-checked against the verdicts
rather than dropped once any of them turn up: a lane keeps running after it
reports — releasing services, stopping the sidecar, uploading — and
`emit --only-if-missing` stands down on a lane that already reported, so a step
that reds the job AFTER the verdict is written leaves no other trace.

Two rules make that enforceable rather than decorative:

- **A lane that reports NOTHING is a failure.** `NO VERDICT` is how the gate
  catches a lane that stopped running — which otherwise looks exactly like a
  lane with no failures. `scripts/ci/tests/test_workflow_verdicts.py` is the
  other half: it fails if any gated job loses its upload step, or if `--expect`
  drifts from `needs`.
- **The job result travels with the lane name.** It is the only way to tell the
  two silences apart: a `skipped` lane (the `changes` job proved its language
  untouched) runs no steps and CANNOT write a verdict, while a lane that ran
  and wrote nothing has lost its reporting. Conflating them either reds every
  TS-only PR or hides the bug the contract exists to catch.

**The gate job itself may never be skipped.** Branch protection counts a
skipped required check as PASSING, so a gate that skipped alongside a failed
detect would publish green. It runs `if: always()`. ci.yml never runs
on a PR edit (a retarget re-runs it through `runner.py rescope`).

`timed_out` is its own status, not a flavour of `fail`, because the two need
opposite reactions: a failure has a finding to open, a timeout has a diff to
split or a cap to raise. The `upload-verdict` composite emits it when the job
is CANCELLED, which is what exceeding `timeout-minutes` produces. A lane killed
by a STEP-level cap surfaces as `error` ("failed before it could report") —
the step outcome does not distinguish a cap from a crash, and guessing would be
worse than saying so.

The three non-bash entrypoints keep the same shape in their own language:
`checks.mjs` and `release.mjs` dispatch on `process.argv[2]` into `cmd*`
functions and exit 2 with the usage on an unknown subcommand; `verdict.py`
dispatches on `sys.argv[1]` into `cmd_<sub>` functions and returns 2 the same
way. Nothing in any of them runs at import time.

## One command line per workflow step

A workflow step is one command line. Any logic beyond that — computing file
lists, parsing output, loops, multi-line shell — lives here and the step calls
it:

```yaml
- name: Compute the mutation matrix
  run: python3 scripts/ci/mutation.py plan
```

Not heredocs, not inline `for` loops, not python embedded in YAML. That is why
the CI-facing subcommands read their inputs from the environment and default
every path: the flags exist so the tests can drive them hermetically.

## Testing

```
pytest scripts/ci
```

The tests drive the real scripts with stubbed externals (a fake `docker` on
PATH, a throwaway git repo, a stubbed `gh api`) — never a reimplementation of
the logic under test. A test that cannot be shown to fail proves nothing:
break the line it covers, watch it go red, restore.

