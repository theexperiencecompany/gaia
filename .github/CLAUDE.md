# CI Architecture & Conventions (.github/)

Read this before touching anything under `.github/`. It encodes decisions that
are invisible from the YAML alone and gotchas that have already burned us.
`workflows/README.md` holds the per-workflow flow diagram — if you change any
trigger, job dependency, deploy condition, or release path, update it in the
same PR (its header says so too).

## One workflow, one gate

**`workflows/ci.yml` ("CI")** is every lint, test, scan and build check behind
one required check, `quality-gate`. It replaced main.yml and code-quality.yml,
which ran 52 jobs per PR push between them, 24 of them for under a minute of
work behind a runner's setup.

- **Tiers.** A PR push runs the fast tier: `select-runner`, `detect`,
  `lint-node` (with the repo-wide policy checks), `lint-python`, `lint-mixed`, `lint-db`, `quality-gate`.
  The merge queue (`merge_group`), master and dispatch run the full tier on top: the
  `unit-a` and `unit-b` slices, the TS tests,
  `test-mutation` on the changed modules (a survivor ejects the PR from its batch), the
  integration, bridge and browser slices (the regression-proof of a test that
  needs services rides integration, so it stays queue-only; a test only the
  service-free slices own is proven by lint-python's `ci:regression-proof` on
  every push, `pytest.sh regression-proof --services false|true` either way,
  with the same outcomes, including "cannot run on base" for a test tree that
  does not collect there), `web-e2e-screen` and `bot-harness-e2e` (the
  screen-over-time e2e flows and the bot harness scenarios on the sim stack, when
  their target's inputs changed; two shards each, every shard on its own stack;
  their nx `events` leave out `pull_request`, so a regression there ejects the PR
  from the queue), `python-audit`, `scan`, `docker-image`, `coverage` and `selfhost-e2e` (the
  `gaia up` + e2e journey, `selfhost-e2e.yml`; merge queue and dispatch
  only, when nx's `cli:selfhost-e2e` is affected). The Schemathesis contract fuzz
  is no tier's lane: it runs only from a dispatch with the `contract_fuzz` input
  (after the integration slice), or locally with `nx run api:test:schemathesis`.
  A PR reaches master
  only through the queue, so the slow checks run once per merge, not once per
  push. `detect` decides the tier (`tier` output); `pytest.sh slices` prints every slice
  and a tier that runs no test-python never starts the job.
- **Verified tier: master deploys the commit the queue tested.** GitHub
  fast-forwards master to the group commit it tested, so a master push whose SHA
  has a green `merge_group` run of ci.yml (`verdict.py queue-verified`, its one
  owner; an unreadable API means the full tier, never verified) runs no check
  lane: `nx_affected.outputs` keeps only what a deploy job waits on
  (`SHIPPED_TASKS`: the web bundle and the usercontent Worker) and the
  checks only a master push runs (analytics-sync, which publishes), the gate
  passes naming the queue run, and `build-images` / `deploy-web` /
  `trigger-build` start as soon as their artifacts exist. A direct push and a
  dispatch take the full tier, which is also where a `__FULL__` whole-tree scan
  still happens. `cache-warm` saves the uv cache on master, which no lane does
  on a verified push: a merge-queue run's caches are scoped to its
  `gh-readonly-queue` ref and no PR can restore them.
- **Grouped jobs.** Every check inside `lint-node`, `lint-python`,
  `lint-mixed`, `scan`, `python-audit` and `ts-build-test` is an
  nx target whose `metadata.ci` names its job, its status (`check`, `area`) and
  any `events`/`branch` it is limited to: `tools/ci/project.json` for the
  repo-wide checks, the code projects' own targets for `api:type-check`,
  `web:build` and the like. The job runs its checks in one
  `runner.py run-job <job>` step and `verdict.py post-statuses --job <job>`
  posts each as a `ci / <area> / <check>` commit status linked to the job
  (skipped on a dispatch, fork and Dependabot PRs, whose token cannot write
  statuses), writes a `<job>/<check>` verdict for each failed one and fails the
  job. Only a check an action runs (semgrep, trivy) or that needs a
  secret (the PostHog ones) is a step, `runner: action`/`step` in its metadata.
- **Never add a check twice.** One check, one nx target, one job.

## Where jobs run: GitHub-hosted first, the home box as light overflow

ci.yml opens with a `select-runner` job (the control-plane runner, no
Tailscale needed) that reads GitHub's hosted queue and the Actions runners API
via `scripts/ci/runner.py select` through the `./.github/actions/select-runner`
composite, once. It publishes three pools — `light` (detect, the lint jobs,
the scans), `heavy` (ts-build-test, the unit slices, the image) and `services`
(the slices and mutation shards that need the test-services namespace) — and
every compute job takes `runs-on: ${{ fromJSON(needs.select-runner.outputs.<pool>) }}`.
Every pool starts on GitHub-hosted; only `light` ever overflows to the box:

1. `ubuntu-24.04` (`HOSTED_LINUX_IMAGE` in `runner.py`) by default (public
   repo: 4 vCPU / 16 GB, 20 concurrent jobs on the org's Free plan).
2. Once GitHub's hosted queue holds `HOSTED_SATURATED_QUEUE_DEPTH` (5) queued
   jobs or more — the 20-job cap is hit; override with the
   `CI_HOSTED_QUEUE_THRESHOLD` repo variable — the `light` pool goes to
   `gaia-home`, and only when it has an idle listener for every light job
   (`BOX_OVERFLOW_DEMAND` in `runner.py`: light 6). A busy box is never queued on; a
   new light lane raises the count. `heavy` and `services` never overflow to
   the box (the same table): a cold TS build takes 22 min there against
   8 min hosted, and unit tests that need real DNS fail on it. Moving the light
   jobs frees hosted slots for them.
3. `heavy` and `services` on a saturated GitHub, and `light` when the box has
   no room, go to `CI_BLACKSMITH_LABEL` (unset: stay queued on GitHub);
   `light` uses `CI_BLACKSMITH_LIGHT_LABEL` instead when set, a smaller size.
4. The deploy path (every x64 `build.yml` job, the master web bundle build,
   `detect` on a master push, both production deploys) runs on
   `CI_DEPLOY_RUNNER`, so a deploy never queues behind PR work.

Fallback: Blacksmith is reached only through four repo variables
(`CI_DISPATCH_RUNNER`, `CI_BLACKSMITH_LABEL`, `CI_BLACKSMITH_LIGHT_LABEL`,
`CI_DEPLOY_RUNNER`). If Blacksmith stops serving jobs, delete all four and
every job falls back to GitHub-hosted:
`for v in CI_DISPATCH_RUNNER CI_BLACKSMITH_LABEL CI_BLACKSMITH_LIGHT_LABEL CI_DEPLOY_RUNNER; do gh variable delete "$v"; done`

Measured: an all-GitHub run (dispatch `force_github`, run 40178782875) went
green in 10.3 min with every job started within 6 s; the box needs 9.6 min
idle, but under load its jobs waited up to 48 min and a merge-queue entry was
ejected for `checks_timed_out`. An unreadable hosted queue keeps GitHub (with
a warning); an unreadable runners list skips the box (with a warning). The
`force_home` dispatch input sends every pool to an online box and fails when
none is; `force_github` skips both probes. No job ever carries a bare
`runs-on: [self-hosted]`. `build.yml` and the deploy workflows are deliberately
NOT routed through it: release images and deploys stay GitHub-hosted. Every
box-only assumption in a lane (the persistent workspace, `RUNNER_LOCAL_CACHE`,
the cpu-slots governor, the shared test services, the `gaia-ci` builder, the
tools `setup.sh` installs) stays behind the box check, because any lane can land
on any of the three. **The box is identified by runner name, never by
`runner.environment`**: Blacksmith reports `self-hosted` too, and every lane
keyed on that broke there (`scan`: `trivy: command not found`; `docker-image`:
"gaia-ci builder missing"). The box's runners are `gaia-home-<n>`
(`RUNNER_NAME_PREFIX` in gaia-infra's `setup.sh`), so an expression asks
`startsWith(runner.name, 'gaia-home-')` and shell asks `ci_on_the_box` from
`scripts/ci/lib/runner-host.sh` (a `run:` block sources it).
`scripts/ci/tests/test_workflow_box_signal.py` fails on any `runner.environment`
or `RUNNER_ENVIRONMENT` in a workflow, composite or `scripts/ci` script.

Consequences to keep in mind when editing a lane:

- **The workspace persists.** Every checkout on the box uses `fetch-depth: 0`
  (`clean:` only off the box): a depth-1 checkout marks the persistent
  clone shallow and the next depth-0 fetch re-unshallows over a residential
  uplink (measured 21-104 s). Off the box a full-history checkout is
  blobless (`filter: blob:none`): every branch's commits and trees but only
  HEAD's blobs, 38 MB instead of 783 MB, and a diff against the base fetches
  the few blobs it reads. `test_workflow_box_signal.py` holds the two apart.
- **Service containers are shared, not per job** — `scripts/ci/test-services.sh`
  namespaces one shared container set per runner instance; every lane that
  starts them must release its namespace in an `if: always()` teardown step
  (`test-services.sh down`). The script decides shared-vs-per-job itself from
  `ci_on_the_box`/`RUNNER_INDEX` — no caller branches on runner kind.
- **Concurrency is per SHA** (`ci-<ref>-<sha>`), not per PR: with a per-PR
  group and cancel-in-progress the new push waits for the old run to FINISH
  cancelling, and a cancelled self-hosted pytest step wedges its worker for the
  listener's 5-minute cancellation timeout. Superseded runs are cancelled
  through the API instead (`scripts/ci/runner.py cancel-superseded`), so a new
  push starts at once.
- `self-hosted-runner/README.md` in the private `gaia-infra` repo documents the
  box, its one pool of ten `gaia-home` runner instances, and the
  install/teardown path. It
  lives there, not here, because this repo is public and the box's topology is
  not.
- **What actually keeps fork code off the box is the repo's fork-PR approval
  policy** (all outside collaborators require approval before any workflow
  runs). `runner.py select` does send a PR whose head repo is not this one to
  the hosted image before it probes the runners API — but that is ROUTING, not a
  security boundary: on `pull_request` a fork supplies its own workflow file,
  so it can choose not to call the composite at all. Do not weaken the approval
  policy on the strength of that check. What keeps the box's PAT away from fork
  code is that GitHub passes no Actions secrets to a fork's `pull_request` run
  at all — `select-runner` states that in its `github-token:` expression rather
  than relying on the default. That job checks out the commit under test, not
  master: a master pin adds no boundary (a same-repo PR edits the workflow
  itself) and makes a selector change untestable on its own PR. The repo is public and the runner
  user's workspace, caches and network are shared state.

## Workflow files are thin orchestration — nothing else

A workflow step is one command line. Any logic beyond that — computing file
lists, parsing output, loops, multi-line shell — lives in a script under
`scripts/ci/` (or `scripts/test/` for tooling), and the step calls it.
**`scripts/ci/CLAUDE.md` is the contract for that directory** — one script per
concept, a new responsibility joins the script for its concept as a subcommand
and never becomes a new file. Read it before adding anything there:

```yaml
- name: Compute the mutation matrix
  run: python3 scripts/ci/mutation.py plan
```

Not heredocs, not inline `for` loops, not python embedded in YAML. Scripts
are reviewable, testable, and don't re-indent badly under YAML parsing.
Every new lane ships its logic in a script from day one.

**A conflicting PR gets no workflow runs.** Empirically verified three
times on this repo: when the PR's `mergeable` state is `CONFLICTING`,
`pull_request`-triggered runs are not created — silently, with no error,
no queued entry, nothing. If CI "stopped" with no new runs, the first thing
to check is `gh pr view --json mergeable`. Keep the branch merged with
`master`; re-merge and resolve before pushing further.

## Skipping work that isn't needed

Four layers, from cheap to precise, all decided in the one `detect` job:

1. **The tier** — a PR push never starts a full-tier job (see above).
2. **Affected nx tasks** — `changes.sh affected` asks `nx affected
   --explain` once (base: the PR's merge-base with `base_ref`, or
   `nrwl/nx-set-shas` on every other event; every task on a dispatch). Every
   check is an nx target and its `inputs` ARE the files that check reads.
   `detect` publishes `tasks` (`<project>:<target>`), and from each target's
   `metadata.ci.job` (filtered by its `events`/`branch` for this run) `jobs`
   and `job_tasks`; a job runs on `contains(fromJSON(needs.detect.outputs.jobs),
   '<job>')` and run-job runs exactly its `job_tasks`. `api:test` opens the
   Python slices the same way. There is no path regex in ci.yml: to change what
   runs a check, change its target's inputs. `scripts/ci/tests/test_workflow_nx_gates.py`
   fails on a gate naming a task nx is never asked about and on a job that does
   not start when detect names it; `test_hook_scopes.py` holds the prek hooks that copy a check's
   files (api-types, analytics-types) equal to its task's inputs;
   `test_nx_affected.py` pins what the manifests and lockfiles select. Only gitleaks and bot-handles run on every change, so `lint-node` starts on every PR.
   A job or check skipped this way counts as PASSING; a failed `detect` fails
   the gate. A workflow-only (`.yml`) PR runs exactly the checks whose inputs
   name `.github` (harness-tests, tool-pins).
3. **`scripts/ci/changes.sh files` inside checks** — scopes each tool to the
   exact changed files. Contract: prints `__FULL__` (push/dispatch → full
   scan), nothing (no relevant changes → skip & pass), or one path per line.
   With `--task`, the paths are the ones nx matched to that task's inputs
   (`detect`'s `task-files` artifact, read through the `task-files` composite as `$TASK_FILES_PATH`; ci:local writes the same file), so a check is never
   handed a file outside what it reads, and `__FULL__` when nx reached the
   task through its config or the CI harness.
   The base is `detect`'s `base_ref`: the PR's real parent, or on a merge
   group the queue's target branch (`merge_group.base_ref`), so the run that
   turns a HEADGREEN queue green covers every PR it merges, not only its own.
   `changes.sh base-rev` is the one place that turns it into a revision.
   Jobs using it need `fetch-depth: 0` checkouts.
4. **`verdict.py reuse-plan` in `detect`** — across pushes to the same PR.
   A check whose last pass on this PR (same base, not a manual re-run) is still
   valid — nx would not select its task for what changed between that pass and this run, on the
   head OR on the base it was merged into: the same answer layer 2 gates it on —
   is skipped and labelled `reused`. The pass is read from the
   check's own `ci / <area> / <check>` commit status, never the job API (a failed
   `continue-on-error` step reports conclusion `success` there). Each plan
   annotates the base tip it validated on its `detect` job
   (`::notice title=reuse-plan base`); a run without that note never anchors.
   A check run-job runs is reusable unless its metadata says `"reuse": false`
   (the audits, which a new advisory breaks without a commit); an action or
   step check always runs. `mise ci:local` picks checks by the same nx tasks.
   Anything the plan cannot read means no reuse.

**Fail loud is non-negotiable in detection code.** Never
`nx ... 2>/dev/null || echo ""` — a broken nx invocation must fail the job.
Swallowed, it yields an empty affected list, every lane skips, and the gate
goes green on an unchecked PR (this bug shipped once; build.yml's variant
could silently skip production deploys).

## Python tests: runner-native against live services

**A PR has no coverage gate.** diff-cover was retired with the slice split: a
PR's slices run a test-impact selection, and a coverage percentage measured
over a subset is not a coverage percentage. The full suite and the 80%
combined gate run in the merge queue (and on a dispatch or direct master push),
before the merge — do not restore diff-cover to a PR lane.

**The queue retries, once, a failure its diff cannot reach.** In a merge
group a red slice hands its failed tests to `test_impact.py retry-scope`,
which reads the slice's impact map and the diff from the map's commit; when
none of them is in the diff's selection, `pytest.sh slice` reruns exactly
those in one fresh serial process. The slice passes only if they all pass,
and its verdict names each `RETRIED` test with the run, so the flake still
gets fixed. A PR push never retries; neither do the browser and bridge slices
(no map), a diff that reaches the whole slice, a collection error, or any
audit or scan lane.

**A flake is tracked, not just warned about.** In the queue and on master the
flake gate lets a test that passes only on its rerun through, and writes it to
`FLAKE_REPORT`; the `Track flaky tests` step then runs `verdict.py flaky-issues`,
which keeps one `flaky: <node id>` issue per test (label `flaky-test`: last
seen run, occurrence count, first-attempt traceback), reopening a closed one.
The step cannot fail the job: a GitHub error is a warning. There is no
quarantine list; the issue is the list, and fixing the test closes it.

`test-python` (and `coverage`) run pytest directly on the runner
against PostgreSQL/Redis/RabbitMQ started by
`scripts/ci/test-services.sh` via the composite action
`actions/setup-python-test-env`. Plain `docker run`, not GitHub `services:`,
because Redis needs a command override (`--databases 32` for xdist isolation)
which `services:` cannot express.

There is no containerised local harness: Dagger was measured slower than the
native lanes on both the GitHub runners and a Mac, and removed. `mise ci:local`
is the one local gate; locally, run test files with `mise test:one`, the
real-infra tier with `mise test:python:real` and the browser stack with
`mise test:python:browser`. The browser slice (`engines: true` in
`test-slices.json`) needs Chromium and an Obscura build, and on Linux the
Fortress release the gaia-fortress image pins (`FORTRESS_BIN`), which only Fortress's own
identity test launches. In CI the engine
slices run as their own job, `test-python-engines` (test-python's steps by YAML
alias), which needs `obscura-bin`: that job builds Obscura through
`.github/actions/build-obscura` (the composite obscura-compat uses, one GHA cache
scope) under a 60-minute cap, so a cold build never spends the slice's 15. The
slice finds both engines through `scripts/ci/browser.sh locate` and fails, never
skips, when either is missing.

Gotcha that will bite conversions: the repo has no `.npmrc` any more — pnpm's
default isolated linker is what runners and dev machines both
get, so a package's bins live in ITS `node_modules/.bin`, not only the repo
root. The device-bridge e2e test resolves `tsx` from both locations, and
`deploy-web.yml` must run wrangler as `pnpm --filter ./apps/web exec`.

## Dead code: tests are NOT live references

Both scanners treat code reachable only from tests as dead — that is the
intended semantic, keep it:

- **vulture** (`[tool.vulture]` in root `pyproject.toml`): `exclude` drops
  `*/tests/*`, `test_*.py`, `conftest.py` from the scan.
- **knip** (`config/knip.config.ts`): every workspace with tests excludes
  `*.test.ts` / `__tests__/**` from `project` — otherwise knip's vitest
  plugin registers test files as entry points and test-only-referenced code
  counts as used. When adding a workspace, add the exclusion.

## The mutation lane's shard count

`scripts/ci/mutation.py plan` fans the changed modules across a matrix, capped
at **the matrix's own `max-parallel`**. Do not raise the cap to "get more
parallelism" — GitHub runs only `max-parallel` jobs at a time regardless, so a
wider matrix cannot finish sooner. What it does cost is one check row per job
(a 430-module diff produced 250 of them, which no reviewer can read past) and a
full checkout + `uv sync` per job rather than per shard.

The plan makes the fewest shards whose estimated cost fits the shard budget
(`scripts/ci/CLAUDE.md`), so a typical PR's handful of modules runs in one
shard. A shard carrying one module is named after it; a packed one says
`shard N/M (K modules)`; the
step then names every failing module in an `::error::` annotation and the job
summary, because "this shard is red" is useless without saying which module.

If the two ever drift, the plan silently either wastes runners or under-uses
them — keep `MAX_SHARDS` and `max-parallel` in step.

## The quality gate

The gate enforces every lane: a lane that is neither `success` nor `skipped`
fails the merge. ci.yml does not run on a title or body edit at all (see
"PR edits" below), so every gate run consolidates a run that had lanes. It
never waits — the old 40-minute poll held a runner for 225 of 431 minutes on
2026-10-23.

**PR edits.** ci.yml listens to the default `pull_request` types only. A run
on `edited` creates every job's check row, so a title or body edit replaced the
head commit's real rows with "Skipped". `edited` still matters for one case, a
retarget, whose lanes must re-scope to the new base: pr-title.yml (which runs on
`edited` for the title check anyway) re-runs the head's latest CI run with
`runner.py rescope` when `github.event.changes.base` is set, force-cancelling it
first if it is still going. A re-run reuses no earlier pass, and detect
resolves the base from the API, so the re-run checks the new base.

**Stacks: full CI on the top PR only.** A PR push whose child PR already
contains its head, while its parent PR is open and not queued, is DEFERRED
(`runner.py stack-scope` in detect, the `deferred` tier): no lane runs, the gate
job reports as `quality-gate deferred (stacked below #N)`, and a pending
`ci / stack / deferred` status says why. The required `quality-gate` context
never reports on that SHA, so GitHub shows it "Expected" and blocks the merge;
renaming is the only safe shape, because a skipped required check counts as
passing. Never deferred: the bottom (base `master`), a PR whose parent PR is
merged, closed or queued, the top, forks, and any run whose stack facts or
status write failed. pr-title.yml's `runner.py restack` re-runs a deferred PR's
latest run in full on the event that makes it the top or next to merge (its
child closed, retargeted away or pushed without it; its parent merged, closed or
enqueued), and the re-run's detect decides again from the live API. Merging a
native `gh stack` PR retargets its child to `master` with no event on the child,
so restack also reads the PRs next to the closed one in its `gh stack`. The merge
queue is untouched: a PR is enqueued only with a real `quality-gate`, and
every PR is tested in full there.

It reaches its verdict through `scripts/ci/verdict.py consolidate`
rather than a hand-rolled result loop, so the gate prints what each lane
actually FOUND (file, line, message) instead of the word `failure`, and a lane
that merely ran out of clock reads `timed_out` rather than `failure`. **New
check: an nx target with `metadata.ci` naming the grouped job that has its
toolchain (`.github/quality-gate/README.md`, "Adding a check"). New job: add it to the gate's `needs:`,
add `<job>=${{ needs.<job>.result }}` to the gate's `EXPECT` env, and end the
job with the `./.github/actions/upload-verdict` composite under
`if: always()`.** Either is enforced from the first run, and
`scripts/ci/tests/test_workflow_verdicts.py` fails if you forget a half. The full contract — the JSON shape, why a
missing verdict is itself a failure, why the job result travels with the lane
name — is in `scripts/ci/CLAUDE.md` under "The verdict contract".

## Suppression hygiene (every inline suppression carries its why)

The `suppression-hygiene` lane is stateless: there is no baseline. A suppression
(`# noqa` / `# type: ignore` / `// biome-ignore`) may only exist inline, at the
offending line, WITH a written reason on that same line —
`tools/lints/check_suppressions.py` fails at the exact line otherwise. Staleness
is hunted by the compilers themselves: mypy's `warn_unused_ignores` flags dead
`# type: ignore`, ruff's RUF100 flags dead `# noqa`, and biome's
`suppressions/unused` diagnostic for dead `// biome-ignore` is gated in the
biome lane. Reproduce locally:
`python3 tools/lints/check_suppressions.py` (add paths to scope). Escape hatches
in `pyproject.toml` (`[tool.ruff.lint] ignore`, `per-file-ignores`, weakening
mypy overrides) must each carry a why-comment beside them — checked by
`tools/lints/check_ignore_whys.py`; see `tools/lints/README.md#ignore-whys`.

## Log readability (for humans AND agents)

Every step follows one convention: step name says WHAT is checked (a check
step's name starts with its id); raw tool output goes inside
`::group::`/`::endgroup::` collapsibles; the last line is a one-line verdict
(`ruff: OK (...)`). Exception: test steps leave pytest/vitest failure output
un-grouped — on failure the traceback is the signal and must be readable
without un-collapsing anything. Custom enforcer scripts print
rule/why/exact-fix/doc-pointer on failure (see `tools/lints/`).

## Known constraints & facts (measured 2026-07)

- Branch protection targets `quality-gate` and `Validate PR Title`
  (pr-title.yml; it runs on a merge group and passes there, since the title
  was validated on the PR), not individual lanes — lanes can be added/removed
  without touching repo settings.
- Nx Cloud is disabled (`NX_NO_CLOUD=true`; plan exceeded — deliberate, don't
  re-enable). There is NO remote nx cache: each CI job recomputes everything.
  The Next.js compiler cache IS persisted (`actions/cache` on
  `apps/web/.next/cache` in ci.yml ts-build-test + desktop-pr-build prepare).
- `nx.json` `defaultBase` is `master` (the single base branch). CI passes
  explicit bases; `defaultBase` matters for local `nx affected` / mise tasks.
- Every tool version has one declaration: Node in `.node-version`, pnpm in
  `package.json#packageManager`, Python in `.python-version`, the Python lint
  and audit tools in the root `pyproject.toml`'s `lint` group (locked in
  `uv.lock`, run with `uv run --frozen --no-build --isolated --only-group lint`),
  biome in `pnpm-lock.yaml`, every remote action by commit SHA, and the
  GitHub-hosted Linux image as `HOSTED_LINUX_IMAGE` in `scripts/ci/runner.py`.
  `tools/lints/check_tool_pins.py` fails on a second copy (a `uvx tool@x`, an
  action on a tag, a `runs-on` naming another Ubuntu release) and on any
  `*-latest` runner label: `ubuntu-latest` rolled to 26.04 job by job and broke
  the Playwright browser install (run 45079269367). Moving to a new image is a
  deliberate bump of that constant and every label the lint then names.
- Never run a linter unpinned in a lane: ruff 0.16.0 shipped new rules
  (ISC004, RUF036) four minutes before a scheduled run and turned the lane
  red with zero code changes. Bump a lint-group pin deliberately and re-lock.
- Test-service images are digest-pinned (`tag@sha256:...`) in
  `scripts/ci/lib/service-images.sh`, the ONLY place a service image
  reference may appear; the tag part is a readability label, the digest is
  what's pulled. The readiness wait recreates a container once on
  timeout (a genuine boot flake costs ~90s instead of a red build); a second
  timeout fails loud with container logs.
- RabbitMQ readiness probes MUST use `docker exec -u rabbitmq`. The image has
  no USER directive, so a plain exec runs as root with
  HOME=/var/lib/rabbitmq; probing during boot creates a root-owned
  `.erlang.cookie` and the server crashes with `eacces`
  (docker-library/rabbitmq#318). This bit us as an intermittent-looking
  failure that was actually a race our own probe caused — restart-retry
  couldn't save it because the recreated container got re-poisoned instantly.
- Wall-clock per PR ≈ the slowest `test-python` slice; the four slices
  (`unit-a`, `unit-b`, `integration`, `bridge`) run concurrently on separate
  runner instances, so the lane costs `max(slice)`, not their sum. Worker
  shares are static per slice and sum to the box — a runtime probe sees zero
  neighbours because the lanes start together.
- `pnpm install --filter <pkg>` does NOT meaningfully shrink installs here:
  with our lockfile it still materializes the full virtual store (verified:
  filtered install still unpacked `next`, ~1.4 GB). Don't reach for it as a
  CI optimization.
- Wall-clock perf assertions in tests must budget for shared-runner jitter
  (a 500ms bound flaked at 506ms; use order-of-magnitude tripwires, ~2x the
  observed worst case).
- Parallelism is detected, not hardcoded: `scripts/ci/runner.py parallel`
  sizes `--parallel` / `-n` from the runner it lands on (16 threads on the home
  box, 4 vCPU on GitHub-hosted). Do not write a bare `-n auto` or
  `--parallel=3` into a lane.
