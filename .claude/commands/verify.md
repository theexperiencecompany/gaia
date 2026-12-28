Check the change before calling it done. Stop and report any failure; do not mark work complete while one stands.

1. Only if the PR conflicts with master or needs something from it: `git fetch origin`, then `git merge origin/master` (never rebase). Do it first, because a merge makes every check run again.
2. Run the tests the change reaches, in one command: `mise test:one <files>`, or `mise test:one:services <files>` when one needs a database. TypeScript: `pnpm nx test <project>`. Never the full suite; that is CI's job.
3. Changed `apps/api` routes or models: `mise api:types`, and commit the result. Changed a Python dependency: `mise ci:local --only pip-audit`.
4. `mise ci:local`, then `mise mutation:one`. The pre-push hook skips whatever passes here, except the dependency audits, which always run.
5. `git push`, then `git status` must show "up to date with origin".

If a check fails, fix the cause. Call it pre-existing only with the same check's result on `origin/master` quoted beside it.
