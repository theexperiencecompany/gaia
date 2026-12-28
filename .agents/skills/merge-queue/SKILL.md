---
name: merge-queue
description: >
  How GAIA's merge queue (gitea-mq) works and how to debug it: a PR that never enters a batch,
  a batch that never starts CI, a batch that landed but master didn't move, ejections, the
  server itself (logs, restart, config, rollback). Use when the queue misbehaves; for
  everyday landing read the `shipping` skill.
---

# The merge queue (gitea-mq)

## What it is

| Piece | Where |
|---|---|
| Queue | gitea-mq, our fork `theexperiencecompany/gitea-mq` (image built there, `ghcr.io/theexperiencecompany/gitea-mq`) |
| Server | Oracle micro VM, `ssh rex-oracle` (the founder's Mac only), `/opt/gitea-mq` (docker compose: `gitea-mq` + Postgres `db`), Caddy in front |
| URL | `https://mq.heygaia.io` (dashboard, `/healthz`, `/webhook/github`) |
| GitHub App | `gaia-merge-queue` (id 6304469), installed on gaia only. Needs Contents, Pull requests, Checks, Administration, Actions and Workflows (all write): without Actions it cannot start or cancel runs, and without Workflows, GitHub refuses any PR that changes `.github/workflows/` |
| Config | `/opt/gitea-mq/.env`; template and rebuild steps in `theexperiencecompany/gaia-infra` `merge-queue/`; secrets in Infisical `gaia` / `production` / `/merge-queue` |
| Rulesets on gaia | `master` (required: `quality-gate`, `Validate PR Title`, threads resolved; App bypass) and `gitea-mq` (required: the `gitea-mq` status) |
| Alerts (Slack) | Grafana `gaia-merge-queue-down` (healthz failing 5 min), `gaia-merge-queue-stuck` (a PR queued over 90 min), `gaia-merge-queue-landing-mismatch` (master differs from the tested tree) |
| Sandbox | `theexperiencecompany/gaia-mq-sandbox`, with its own App and a queue on `gaia-home-server`: where every queue change is tested |

Settings that matter: `GITEA_MQ_BATCH_MAX=5`, `GITEA_MQ_BATCH_JOIN_WINDOW=1m` (late join),
`GITEA_MQ_BATCH_PARALLEL=1` (one batch at a time: two at once took 14 and 19 min, one alone 7),
`GITEA_MQ_FAIL_FAST=true` (the first failed job ends the batch), `GITEA_MQ_REQUEUE_ON_PUSH=true`
(a push keeps the label), `GITEA_MQ_LABEL_PREFIX=none` (no status labels),
`GITEA_MQ_BLAME_WORKFLOW=ci.yml` (find the culprit by testing each PR alone; empty only splits),
`GITEA_MQ_CHECK_TIMEOUT=75m`, `GITEA_MQ_SKIP_QUEUE_IF_UP_TO_DATE=false` (never land on the
PR's own fast checks), `GITEA_MQ_BATCH_LAND=squash-each` (each PR lands as its own GitHub
squash merge: one commit per PR, the PR shows Merged).
The image tag is in `/opt/gitea-mq/docker-compose.yml`.

## The flow, and what each state means

1. `mise pr:ship` adds `merge-queue` to the PR as it is (a stack out of order is rebased and pushed first).
2. Held: its own required checks (`quality-gate`, `Validate PR Title`) aren't green, it has an
   open review thread, or it conflicts with master. The PR's `gitea-mq` check says which. For
   a stack, every member must pass.
3. Queued, then in batch N. gitea-mq builds branch `gitea-mq/batch/N` (master + members) and
   CI runs on that push. ci.yml treats it as a merge-queue run: `CI_EVENT=merge_group`,
   `QUEUE_BASE_REF=master` (one definition at the top of ci.yml). A stack is a batch of its own,
   tested as one diff, so stacking doesn't shorten mutation (`shipping` skill, "Stacks").
   The next batch is built when N ends.
4. Just before landing, every PR's threads and required checks are read again.
5. Green: gitea-mq squash-merges each PR through GitHub, in queue order, pinned to the head
   it tested, then checks master's tree equals the tested tree. A PR GitHub refuses is
   ejected with GitHub's own message and the rest are retested. master's push run finds the
   green batch run by identical tree (`verdict.py queue-verified`) and deploys without
   re-testing. A stack lands with one GitHub stack merge, also one commit per PR.
6. Red: gitea-mq finds the PR that broke it. It starts ci.yml on every PR alone, twice and all
   at once, limited to the checks that failed (`-f base=master -f only=[…]`, on branches
   `gitea-mq-alone/<batch>-<build>/<pr>-<n>`). A PR that fails both times is ejected with a comment
   and the rest is tested again together. When none does, the failure was random or needs two PRs
   together: the batch gets one more build, then is split in halves until the culprit is alone.
   Splitting is also the fallback whenever the runs give no answer.

## Seeing what's going on (no ssh needed)

```bash
gh pr view <N> --json labels,statusCheckRollup \
  --jq '[.labels[].name], [.statusCheckRollup[]|{n:(.name//.context),s:(.conclusion//.state//.status)}]'
git ls-remote origin 'refs/heads/gitea-mq/*'                  # batches in flight
gh run list -b gitea-mq/batch/<N> -w ci.yml -L 3              # the batch's CI
gh pr list --label merge-queue                                # everything shipped and not landed
curl -s https://mq.heygaia.io/healthz
```

Dashboard: `https://mq.heygaia.io/repo/github/theexperiencecompany/gaia` (one PR: `/pr/<N>`).

## With ssh (founder's Mac)

```bash
ssh rex-oracle 'sudo docker compose -f /opt/gitea-mq/docker-compose.yml logs --since 30m gitea-mq' \
  | grep -vE 'reconciled|DEBUG'
ssh rex-oracle 'cd /opt/gitea-mq && sudo docker compose up -d gitea-mq'   # restart (state is in Postgres)
ssh rex-oracle 'cd /opt/gitea-mq && sudo docker compose exec -T db psql -U gitea-mq gitea-mq -c "\dt"'
```

Log lines to grep: `enqueued PR`, `batch formed|built|joined late|landed|done`,
`batch failing fast`, `batch member ejected`, `PR left the queue`, `level=ERROR`. Recreating the
container drops its old logs.

## Symptoms

| Symptom | Usual cause | Fix |
|---|---|---|
| Labelled but never in a batch | Its `gitea-mq` check gives the reason: red checks, an open thread, a conflict (GitHub starts no CI on a conflicting PR) | Fix that; it enters by itself |
| `PR left the queue after a new push` | Someone pushed to a queued PR | Expected: it re-enters once the new checks pass |
| Stack refused: "Stack needs to be rebased" | A member's branch doesn't contain the one below it | `mise pr:ship <top>`, which rebases it |
| Mutation modules "TIMED_OUT ... not started" | `mutation.py plan` underestimated a shard | Not the PR's code: ship it again (the next plan uses the measured times); if it repeats, fix the estimate |
| A batch branch exists but no CI run | ci.yml's `push` trigger or `CI_EVENT` don't cover `gitea-mq/**` | Check the top of ci.yml and `pr-title.yml`'s push trigger |
| Ejected: "A stack member cannot be merged" | A member has unresolved review threads or a missing required check; gitea-mq checks before CI | `mise pr:comments <each member>`; resolve, then `mise pr:ship <top>` |
| Ejected for missing `workflows` permission | The App lost the Workflows permission | Org settings → GitHub Apps → gaia-merge-queue → Permissions → Workflows: read and write, then accept it on the installation |
| Ejected for a merge conflict that `git merge-tree origin/master <head>` says is clean | Not a conflict: read the full GitHub message in the ejection comment and the log line | Fix that cause; never re-queue blindly |
| Grey cancelled runs on master | Each squash merge pushes master once; `runner.py cancel-superseded` cancels all but the last | Expected; the last one deploys |
| `gitea-mq` says "testing each PR alone" for over 30 min | The runs on `gitea-mq-alone/…` never finished | It splits the batch by itself after 30 min; look at those runs |
| Log: `PR could not be tested alone; bisecting instead` | The App lacks Actions: write, or ci.yml refused the check's name | The log line has GitHub's message |
| Everything slow, nothing ejected | Batch CI waiting for runners | `mise ci:status` on the batch run; check runner waits |
| Queue empty but PRs labelled | Server down or webhooks failing | `curl …/healthz`, the logs, GitHub App → Advanced → recent deliveries |

## Changing the queue

Never deploy an image that hasn't passed the sandbox. The fork's own tests use a fake GitHub,
and every bug on 2026-12-20 was real GitHub behaving differently.

1. In the fork, on branch `sandbox/real-github`: `./sandbox/run.sh <image>` replays single PRs,
   stacks, conflicts, failures, pushes mid-batch and crashes mid-landing on real GitHub (about
   an hour; add scenario names to run a few). Every scenario must pass.
2. On `rex-oracle`, in `/opt/gitea-mq`: `pg_dump` the database into `backups/`, copy
   `docker-compose.yml` to `docker-compose.yml.bak-<current sha>`, set the new image tag, then
   `sudo docker compose up -d gitea-mq`. A testing batch survives the restart.
3. Check the startup log line, `/healthz`, and the next landing.

Roll back by copying the newest `docker-compose.yml.bak-*` (or `.env.bak-*`) back and running
the same `up -d`. Go back one version at a time: anything older than
`27424ec` can't land a stack.

## Rollback to GitHub's merge queue

1. Turn off the `gitea-mq` ruleset (enforcement `disabled`).
2. Re-add the `merge_queue` rule to the `master` ruleset from
   `gaia-infra/merge-queue/github-ruleset-with-merge-queue.json` (`gh api -X PUT …/rulesets/<id>`).
3. `ssh rex-oracle 'cd /opt/gitea-mq && sudo docker compose stop gitea-mq'`.
4. Agents enqueue with the GraphQL `enqueuePullRequest` mutation (or `gh stack merge` for a
   stack) until gitea-mq is back.

## Lessons already paid for

- A stack lands only if every member is mergeable (threads, required checks). `pr:ship`
  checks every member; gitea-mq checks before CI and verifies the merge happened.
- GitHub's API answers 409 for more than conflicts (missing permission). gitea-mq treats
  only "Merge conflict" as a conflict; anything else retries or ejects with the message.
- GitHub's list-PRs endpoint has no `mergeable` field, and its merge endpoint refuses PRs in a
  stack. Check the live response before relying on a field.
- The App bypasses the `master` ruleset, so GitHub enforces nothing on its merges. Any rule that
  must hold is checked by the queue itself.
- `GITEA_MQ_SKIP_QUEUE_IF_UP_TO_DATE` must stay `false`, or a PR already on master's tip lands
  on its fast PR checks alone.
