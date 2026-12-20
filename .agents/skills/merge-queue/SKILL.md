---
name: merge-queue
description: >
  How GAIA's merge queue (gitea-mq) works and how to debug it: a PR stuck in `mq/waiting`,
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
| GitHub App | `gaia-merge-queue` (id 6304469), installed on gaia only. Needs Contents, Pull requests, Checks, Administration and Workflows (all write): without Workflows, GitHub refuses any PR that changes `.github/workflows/` |
| Config | `/opt/gitea-mq/.env`; template and rebuild steps in `theexperiencecompany/gaia-infra` `merge-queue/`; secrets in Infisical `gaia` / `production` / `/merge-queue` |
| Rulesets on gaia | `master` (required: `quality-gate`, `Validate PR Title`, threads resolved; App bypass) and `gitea-mq` (required: the `gitea-mq` status) |
| Alert | Grafana `gaia-merge-queue-down` (healthz failing 5 min, Slack), not live until #2409 is deployed |

Settings that matter: `GITEA_MQ_BATCH_MAX=5`, `GITEA_MQ_BATCH_JOIN_WINDOW=3m` (late join),
`GITEA_MQ_CHECK_TIMEOUT=75m`, `GITEA_MQ_SKIP_QUEUE_IF_UP_TO_DATE=false` (never land on the
PR's own fast checks), `GITEA_MQ_BATCH_LAND=squash-each` (each PR lands as its own GitHub
squash merge: one commit per PR, the PR shows Merged), `GITEA_MQ_PRIORITY_LABEL=hotfix`.
The image tag is in `/opt/gitea-mq/docker-compose.yml`.

## The flow, and what each state means

1. `mise pr:ship` adds `shipping` (turns mutation on for its push), pushes, then adds
   `merge-queue`.
2. `mq/waiting`: gitea-mq has the PR but its own required checks (`quality-gate`,
   `Validate PR Title`) aren't green yet. For a stack: every member's.
3. `mq/queued`: green, waiting for the current batch to finish.
4. `mq/batch-N`: in batch N. gitea-mq builds branch `gitea-mq/batch/N` (master + members) and
   CI runs on that push. ci.yml treats it as a merge-queue run: `CI_EVENT=merge_group`,
   `QUEUE_BASE_REF=master` (one definition at the top of ci.yml).
5. Green: gitea-mq squash-merges each PR through GitHub, in queue order, pinned to the head
   it tested, then checks master's tree equals the tested tree. A PR GitHub refuses is
   ejected with GitHub's own message and the rest are retested. master's push run finds the
   green batch run by identical tree (`verdict.py queue-verified`) and deploys without
   re-testing.
6. Red: gitea-mq splits the batch to find the PR that broke it, lands the rest, ejects the
   culprit with a comment.

## Seeing what's going on (no ssh needed)

```bash
gh pr view <N> --json labels,statusCheckRollup \
  --jq '[.labels[].name], [.statusCheckRollup[]|{n:(.name//.context),s:(.conclusion//.state//.status)}]'
git ls-remote origin 'refs/heads/gitea-mq/*'                  # batches in flight
gh run list -b gitea-mq/batch/<N> -w ci.yml -L 3              # the batch's CI
gh pr list --label merge-queue --json number,labels \
  --jq '.[]|"#\(.number) "+([.labels[].name|select(startswith("mq/"))]|join(","))'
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
`removed PR due to new push`, `dequeued PR`, `stack merge not reported`, `level=ERROR`.

## Symptoms

| Symptom | Usual cause | Fix |
|---|---|---|
| Stuck `mq/waiting` | The PR's own `quality-gate` is red or still running; or (stack) a lower PR has no gate: its CI was deferred | Fix the red check. For a stack, the `merge-queue` label re-runs every deferred layer (`runner.py restack`); if it didn't, push the stack again with `mise pr:ship <top>` |
| `removed PR due to new push` | Someone pushed to a queued PR | Expected: ship it again when the fix is in |
| A batch branch exists but no CI run | ci.yml's `push` trigger or `CI_EVENT` don't cover `gitea-mq/**` | Check the top of ci.yml and `pr-title.yml`'s push trigger |
| Ejected: "A stack member cannot be merged" | A member has unresolved review threads or a missing required check; gitea-mq checks before CI | `mise pr:comments <each member>`; resolve, then `mise pr:ship <top>` |
| Ejected for missing `workflows` permission | The App lost the Workflows permission | Org settings → GitHub Apps → gaia-merge-queue → Permissions → Workflows: read and write, then accept it on the installation |
| Ejected for a merge conflict that `git merge-tree origin/master <head>` says is clean | Not a conflict: read the full GitHub message in the ejection comment and the log line | Fix that cause; never re-queue blindly |
| Grey cancelled runs on master | Each squash merge pushes master once; `runner.py cancel-superseded` cancels all but the last | Expected; the last one deploys |
| Everything slow, nothing ejected | Batch CI waiting for runners | `mise ci:status` on the batch run; check runner waits |
| Queue empty but PRs labelled | Server down or webhooks failing | `curl …/healthz`, the logs, GitHub App → Advanced → recent deliveries |

## Rollback inside gitea-mq

- Landing mode: `sudo cp -f /opt/gitea-mq/.env.bak-fast-forward /opt/gitea-mq/.env`, then
  `sudo docker compose up -d gitea-mq` (back to fast-forwarding the tested batch commit).
- Whole build: `sudo cp -f docker-compose.yml.bak-join-window docker-compose.yml`, same restart.
- Restart only when no batch is landing (`batch landed` not mid-way in the log); a testing
  batch survives a restart.

## Rollback to GitHub's merge queue

1. Turn off the `gitea-mq` ruleset (enforcement `disabled`).
2. Re-add the `merge_queue` rule to the `master` ruleset from
   `gaia-infra/merge-queue/github-ruleset-with-merge-queue.json` (`gh api -X PUT …/rulesets/<id>`).
3. `ssh rex-oracle 'cd /opt/gitea-mq && sudo docker compose stop gitea-mq'`.
4. Agents enqueue with the GraphQL `enqueuePullRequest` mutation (or `gh stack merge` for a
   stack) until gitea-mq is back.

## Lessons already paid for

- Queue label before push = the old commit gets batched, then dropped on the push.
  `pr:ship` pushes first.
- A stack lands only if every member is mergeable (threads, required checks). `pr:ship`
  checks every member; gitea-mq checks before CI and verifies the merge happened.
- GitHub's API answers 409 for more than conflicts (missing permission). gitea-mq treats
  only "Merge conflict" as a conflict; anything else retries or ejects with the message.
- Change the queue only while it is idle, one change at a time, with the rollback ready.
- `GITEA_MQ_SKIP_QUEUE_IF_UP_TO_DATE` must stay `false`, or a PR already on master's tip lands
  on its fast PR checks alone.
- Stack CI deferral keys on the queue label (`runner.py stack-scope`), not GitHub's
  `isInMergeQueue`, which gitea-mq never sets.
