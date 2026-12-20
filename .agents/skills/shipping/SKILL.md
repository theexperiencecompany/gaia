---
name: shipping
description: >
  How a GAIA PR gets from a branch to master: what CI runs on a push and in the
  merge queue; landing with `mise pr:ship`; stacks; what to do when the queue ejects a PR;
  running integration tests your machine can't run with `mise test:remote`. Use whenever a
  PR is ready to land, was ejected, or you're unsure what CI will run.
---

# Shipping a PR

master only moves through the merge queue (gitea-mq). You never merge, queue or label by
hand: you run one command and move on.

## What runs when

| Stage | Runs | Time |
|---|---|---|
| Push to a PR | lint, format, types, db lints | about 3–5 min |
| `mise pr:ship` | nothing: it adds the `merge-queue` label to the PR as it is, so a PR whose push checks are green enters a batch at once | seconds |
| Merge-queue batch (up to 5 PRs, one CI run) | everything: unit and integration tests (Python and TS), mutation of the changed code, e2e, builds, web bundle, desktop package, scans, coverage | about 10–25 min |
| master | nothing again: it deploys the commit the batch tested | deploy only |

So a push tells you little, and a failing test or a mutation survivor ejects the PR from its
batch. Run the tests your change reaches yourself before you ship.

## Before you ship

1. `git fetch origin && git merge origin/master` (plain merge, never rebase) when GitHub
   reports the PR conflicting with master; `pr:ship` refuses a conflicting PR.
2. Run the tests your diff reaches, one heavy process at a time:
   - unit and touched test files: `mise test:one <files>`;
   - integration/contract/e2e files that call code you changed (find callers, not just files
     you edited): `mise test:one:services <files>`, or, when your machine can't run the
     services (no Docker, a stuck Postgres), `mise test:remote <files>`. It runs them on CI
     with real Postgres, Redis and RabbitMQ in about 5 min and prints the failures. Push
     first; it tests the pushed head. The render tests install the Chromium shell they
     launch on first use, so they run on a Mac too;
   - the sim-stack e2e suites, when your diff reaches the chat, web or bots: boot
     `mise dev --sim` (team members: `mise infisical -- dev --sim`), then
     `mise e2e:web:screen` and `pnpm nx run bot-harness:e2e`, then `mise sim:down`.
3. Lint and types for the languages you touched (`mise run lint:py`, `mise run lint`,
   `mise run type-check`).
4. When the PR is ready, comment `@coderabbitai review` (it reviews only on request), then fix or
   answer and resolve its threads before `mise pr:ship`. Resolve every review thread, on every PR of a stack.

## Ship

```bash
mise pr:ship <PR> [<PR>…]
```

It refuses a closed or draft PR, an unresolved review thread, a title that isn't a
conventional commit (on every PR of a stack, not just the top), or a PR GitHub reports as
conflicting with master (merge `origin/master` into the branch, push, run it again). It
touches nothing else: no merge, no squash, no push, so the checks the PR already passed still
hold. It adds the queue label and exits. A stack is rebased onto master and pushed first.
A PR over 50 files ships with a warning: split it into a stack next time (`gh stack`), so
one failure doesn't block ten features.

For a stack, pass the TOP PR only. The queue tests the whole stack once and lands it with
GitHub's stack merge. Land each layer when it is ready rather than collapsing a stack into
one big PR at the end.

A production-down fix: also add the `hotfix` label; the queue tests it before anything else.

## After you ship

Don't wait, poll or watch. The queue:
1. waits for the PR's own ship checks (PR label `mq/waiting`),
2. puts it in the next batch (`mq/queued`, then `mq/batch-N`), up to 5 PRs per CI run; a PR
   queued within 3 minutes of a batch starting joins it,
3. lands it on master when the batch is green.

Dashboard for one PR: `https://mq.heygaia.io/repo/github/theexperiencecompany/gaia/pr/<N>`.

## When it's ejected

The queue comments on the PR naming the failing check (on a red batch it splits the batch to
find the PR that broke it; the others land).

1. `mise ci:status <PR>` (or the batch run linked in the comment) for the failing tests.
2. Reproduce with `mise test:one` / `mise test:one:services` / `mise test:remote`.
3. Fix the root cause, then `mise pr:ship <PR>` again.

Re-ship without a code change only when the failure is proven infrastructure (a runner
outage) or a test already tracked as flaky (an open `flaky-test` issue names it).

## Never

- `gh pr merge`, a GitHub merge API call, or adding/removing `merge-queue` / `mq/*` labels by
  hand: `pr:ship` and the queue own them.
- Pushing to a PR while it is in a batch: the push removes it from the queue. Fix, then
  `mise pr:ship` again.
- Polling CI in a loop or a long `sleep`. One `mise ci:watch <PR>` in the background if you
  must wait for something specific.

When the queue itself misbehaves (nothing moves, a batch landed but master didn't), read the
`merge-queue` skill.
