# The deterministic e2e lane

`tests/**/*.e2e.ts` drives the web app through the `e2e` framework with exact
locators and `expect`: no model calls, no retries, one worker. This page covers
how CI runs it, what makes it run, and how to reproduce the same run locally.

The suite itself (what to test and how to write a spec) is documented in
`tests/README.md`. This page is the CI half.

## Job graph

```
ci.yml
  select-runner ─┐
  detect ────────┴─► e2e-agentic ─► quality-gate (required check)
```

- `detect` decides whether the lane runs at all (step `Scope the deterministic
  e2e lane`, output `e2e_agentic`).
- `e2e-agentic` is a `workflow_call` job in `ci.yml` that calls
  `.github/workflows/e2e-agentic.yml`. The workflow is the one definition of
  the lane: it boots the sim stack, seeds, runs the suite, uploads the report,
  the stack logs and the lane's verdict.
- `quality-gate` needs it and consolidates `verdict-e2e-agentic` like every
  other lane. A skipped lane passes (the change proved it had nothing to
  check); a lane that ran and reported nothing fails.

The check appears in the PR's list as `e2e-agentic / e2e (web, deterministic)`.

## What makes it run

Events (from `ci.yml`): `pull_request`, `merge_group`, `push` to `master`, and
`workflow_dispatch`. A `verified` master push skips it: the merge queue already
ran it on that commit.

A change runs the lane when it touches any of these paths:

| Path | Why |
| --- | --- |
| `apps/web/` | the app under test |
| `apps/api/` | the API every flow drives |
| `libs/shared/ts/` | the shared library the app imports |
| `libs/shared/py/` | the shared library the API imports |
| `scripts/ci/sim-stack.sh` | the stack the lane boots |
| `tools/llm-stub/` | the scripted model the chat flows use |
| `tests/` | the suite, its fixtures and support code |
| `e2e.config.ts` | targets, workers, timeouts, reporters |
| `.github/workflows/e2e-agentic.yml` | the lane itself, so a change to it is testable on its own PR |

On a push or a dispatch there is no base to diff against, so every lane scans
the whole tree and this one runs.

**Why paths and not nx.** Every other lane is selected by `nx affected` through
a target's `metadata.ci.job`, but `tests/` and `e2e.config.ts` belong to no nx
project, so `nx affected` can never reach this lane: a PR that only edits a spec
would not run it. The path list lives in `detect` with that reason in a comment.
The durable fix is a noop `ci:e2e-agentic` target in `tools/ci/project.json`
whose `inputs` name these paths and whose `metadata.ci.job` is `e2e-agentic`, as
`ci:web-bundle` does for `web-build`. The gate then becomes
`contains(fromJSON(needs.detect.outputs.jobs), 'e2e-agentic')` like every other
lane, and the api and sim-stack inputs can be named there too.

## Secrets

None. The suite runs on the scripted LLM (`scripts/ci/sim-stack.sh`) and the dev
auth bypass, so there is no model key and no user credential.

## The pull request comment

`@e2e-dev/github` posts one sticky comment with the run's results, edited in
place on a rerun, and copies it to the job summary. Two prerequisites are not in
this change and must land before the comment appears:

1. `@e2e-dev/github` added as a dev dependency in the root `package.json`.
2. `github()` added to `reporters` in `e2e.config.ts`:

   ```ts
   import { github } from "@e2e-dev/github";
   // ...
   reporters: ["list", "junit", htmlReporter(), github()],
   ```

   It has to be the config: the CLI's `--reporter` flag only accepts the
   built-in ids and explicitly cannot name a third-party reporter, so there is
   no way to turn it on from the workflow alone. A config-level reporter is
   inert away from CI: outside GitHub Actions it writes nothing, and inside it
   with no `GITHUB_TOKEN` it writes the job summary instead of a comment. That
   is what keeps local runs quiet without a flag.

Where the token goes. `ci.yml`'s `e2e-agentic` job and the called workflow both
grant `pull-requests: write`; a called workflow can only narrow what the caller
grants, so both are required. The run step receives `GITHUB_TOKEN` only when the
event is a `pull_request` whose head repository is this repository. A fork's
token is read-only, so the reporter would attempt a comment and fail; with no
token it writes the job summary and posts nothing. On a push, a merge group and
a dispatch there is no pull request to comment on, so the token is absent and
the results go to the job summary.

## Caches

| Path | Key | Restores from |
| --- | --- | --- |
| `~/.cache/ms-playwright` | `e2e-playwright-<os>-<arch>-<pnpm-lock hash>` | the same lockfile; a dependency bump redownloads |
| `.e2e/timings.json` | `e2e-timings-<branch>-<run id>-<attempt>` | the same branch's newest entry, then `master`'s |

The timing history orders test files longest-first. With `workers: 1` in
`e2e.config.ts` it is a record rather than a speedup; it starts paying off the
day the suite can run more than one worker.

## Reading a failure

- The lane's verdict carries each failed test at its own file and line. Open it
  from `quality-gate`'s table, or run `mise ci:remote <pr>`.
- `e2e-agentic-report` holds `.e2e/report.json`, `.e2e/junit.xml`,
  `.e2e/report.html` and `.e2e/results` (screenshots, traces, videos retained on
  failure).
- `e2e-agentic-stack` holds the sim stack's logs, uploaded only on failure.
- The suite is locator-only. There is no model call to debug, and no cache to
  refresh.

## Run the same lane locally

Against a sim stack you start yourself, which is what `mise dev --sim` boots
(stub, API, ARQ worker, web, dev auth bypass):

```bash
mise dev --sim                                          # terminal 1
pnpm exec e2e-web install chromium --with-deps           # once per browser version
pnpm exec e2e run --exclude-tag screen --strict-cache --reporter list,junit
mise run sim:down
```

That is the CI command exactly, minus the CI-only env (`CI=true`,
`E2E_TELEMETRY_DISABLED=1`, `SEED_POSTMARKS=0`). To iterate on a single spec,
add a path filter or `--grep`.

`mise run e2e:agentic` is the short form of the run command; it does not pass
`--strict-cache`, so use the explicit command when reproducing a CI failure.

## Payment tests

`tests/flows/checkout.e2e.ts` and `tests/flows/onboarding-complete.e2e.ts` are
tagged `payments` and use the real Dodo test mode, the same SDK and endpoint as
production. They need:

- Repository secrets `DODO_PAYMENTS_API_KEY` (a Dodo test key) and variable
  `DODO_BASE_URL` (`https://test.dodopayments.com/`).
- `apps/api/scripts/seed_dev_plans.py` run after the sim stack is up and before
  the suite. It reads the real Pro test-product prices and writes the plan rows.
- The two test products to stay in the Dodo test account. If they are missing,
  the seed fails with Dodo's response and the lane is red on setup, not on a
  fake checkout.

Without the key the lane excludes `payments` and the rest still runs. Forks do
not receive the secret, so they never run the payment flows.

## Adding the lane to a new event or path

Both live in `ci.yml`: the `e2e-agentic` job's `if` and `detect`'s `Scope the
deterministic e2e lane` step. Keep the two in step with the table above, and
keep the path list in the comment on the step rather than only here.
