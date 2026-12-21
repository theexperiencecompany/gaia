---
name: shipping
description: >
  The shortest path from a change to master: what to run before you push, landing with
  `mise pr:ship`, what the merge queue does next, stacks, and what to do when it ejects a PR.
  Use whenever you open, finish or land a PR, a PR was ejected, or you're unsure what CI runs.
---

# Shipping a PR

## The shortest path

1. Branch off `origin/master`. Keep it to one change and under 50 files.
2. Before you push, run what your change can break (next section). This is the step that
   saves time: a push runs no tests, so a broken one shows up only in the queue.
3. Push and open the PR (`writing-pull-requests` skill).
4. Comment `@coderabbitai review`. Fix or answer each comment and resolve its thread.
5. `mise pr:ship <PR>`. Do it right away: it doesn't need the push checks to be finished.
6. Stop. Don't watch or poll. The queue lands the PR, or comments on it saying what failed.

About 15 minutes from step 5 when the push checks are already green, about 27 from a fresh push.

## Before you push

One heavy command at a time. Run only the rows your change reaches.

| You changed | Run |
|---|---|
| any Python | `mise run lint:py`, `mise ci:local`, `mise test:one <test files>` |
| `apps/api/app/**` | also `mise mutation:one <changed modules>`: a surviving mutant ejects the PR |
| code that integration, contract or e2e tests call (search for callers, not only files you edited) | `mise test:one:services <files>` |
| any TypeScript | `mise run lint`, `mise run type-check`, the project's tests |
| chat, web or bot behaviour | `mise dev --sim`, then `mise e2e:web:screen` and `pnpm nx run bot-harness:e2e`, then `mise sim:down` |

Can't run the services here? Push, then `mise test:remote <files>` runs them on GitHub in
about 5 minutes. `mise ci:local --list` has the local command for every other CI job.

## What runs when

| Stage | Runs | Time |
|---|---|---|
| Push | lint, format, types, database schema checks | about 11 min |
| `mise pr:ship` | nothing: it adds the queue label | seconds |
| Queue batch (up to 5 PRs tested together) | everything else: all tests, mutation, e2e, builds, scans, coverage | about 15 min; 20-30 for self-host or large database changes |
| master | nothing again: it deploys what the batch tested | deploy only |

`pr:ship` refuses a draft, an unresolved review thread, a title that isn't a conventional
commit, or a conflict with master (`git merge origin/master`, never rebase; push; run it again).

## While it's in the queue

The PR's `gitea-mq` check says where it is, or why it's held ("Not queued: this PR's checks
failed", "conflicts with master"). Dashboard:
`https://mq.heygaia.io/repo/github/theexperiencecompany/gaia/pr/<N>`.

Pushing a fix is fine. The PR leaves its batch and re-enters by itself once the new checks
pass; you don't ship it again.

## When it's ejected

The queue comments with the failed job, its first errors and a command to read the rest. An
ejected PR has lost its label, so it needs shipping again.

1. `mise ci:status <PR>` for the full failure.
2. Reproduce it with the command from the table above, and fix the cause.
3. Push, then `mise pr:ship <PR>`.

Ship again without a code change only when the cause isn't your code: a runner outage, a test
with an open `flaky-test` issue, or a mutation module reported "TIMED_OUT ... not started".

## Stacks

Use a stack (`gh-stack` skill) when a change is over 50 files or has parts worth reviewing alone.

- Ship the TOP PR only: `mise pr:ship <top>`. It rebases and pushes the stack, so the push
  checks run once more first.
- Every PR needs green checks and no open threads, and must contain the PR below it, or
  GitHub refuses the whole stack.
- The queue tests the stack once, by itself, and lands one commit per PR.

## Never

- Merge by hand (`gh pr merge`, `gh stack merge`, the merge button) or touch the
  `merge-queue` label yourself.
- Poll CI. If you must wait for one result, run `mise ci:watch <PR>` once in the background.

If the queue itself looks broken, read the `merge-queue` skill.
