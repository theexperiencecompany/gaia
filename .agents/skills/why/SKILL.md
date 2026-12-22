---
name: why
description: "Use for 'why does X work this way', 'why we picked Y', design rationale, regressions, postmortems, or data-backed thresholds. Returns a cited read on decisions and tradeoffs. Use explore-codebase for runtime behavior."
disable-model-invocation: true
license: MIT. Based on the pstack skill by Lauren Tan (https://github.com/cursor/plugins).
---

# Why

Answer from the record, not the code: read the commits and PR discussions that introduced the target and each later change, and other sources if the trail is thin. Cite what the authors wrote, mark your own inferences as inferences, and say what the record does not answer.

## In GAIA

- History is squash-merged, so the PR number is in the commit subject (`fix(scope): ... (#1234)`). Read the discussion with `gh pr view <n> --json title,body,comments`.
- When the commit trail is thin, check `docs/`, `openspec/`, and the area's `CLAUDE.md`. Those files record decisions the code cannot.
- Mark what you inferred from the current design as inference. This repo has load-bearing oddities whose reason is no longer in the record; "the record does not say" is a valid answer.
