---
name: blast-radius
description: "Find what a change could break somewhere else before it ships, beyond the diff, and prove the one fact it's safe because of by running real code instead of writing it up. Use for 'blast radius of X', 'what could this break', or reviewing a small diff you don't trust."
disable-model-invocation: true
license: MIT. Based on the pstack skill by Lauren Tan (https://github.com/cursor/plugins).
---

# Blast radius

Find what a change breaks somewhere else, before it ships. Use for "blast radius of X", "what could this break", or reviewing a small diff you don't trust yet.

Companion to `explore-codebase` for runtime behavior and `why` for design rationale. Blast radius tells you what it breaks somewhere else.

Listing the callers is not the job. The agent can grep those in a second. The job is the breakage grep won't show you.

## Don't trust your own writeup

A blast-radius writeup that sounds right is worthless. It reads as convincing whether or not it's true. So don't hand back the writeup. Find the one or two facts the whole thing depends on and prove them by running code.

### How sure are you

For each fact the change's safety depends on, get it as far down this list as is cheap, and say where it stopped.

1. You said so. Worthless on its own.
2. You pointed at the line. A real `file:line`, or the library's own source.
3. You showed the bad case can't happen. You walked the failure step by step and it doesn't reach.
4. You ran it. A script or test that calls the real code and fails loud if you're wrong.
5. You reproduced it in the running app.

Step 4 is usually one small script that imports the same library the app ships and calls the exact function you're worried about.

## Steps

1. Read the change. The diff, the symbols it adds, changes, and deletes, and what it now does differently, including the part the diff doesn't spell out. Pull the PR and its commits.
2. Find the one fact it's safe because of. Most changes that look risky are safe because of a single fact, like "this call only drops already-dead cache entries and does nothing else". Find that fact. If it holds, most risky cases are cleared at once. Spend your time here, not on a long list of maybes.
3. Look where grep stops. Read the source of the library you call, and check its pinned version and any local patch. Work out when things run: React effects and teardown, server versus client components in Next.js, the order background jobs land in. Follow what a symbol search misses: the JSON an API returns, a DB column, a wire format, another language reading the same bytes, a feature flag, code three hops downstream.
4. Be honest about each risk. Give it a real chance of happening and a real cost if it does. Keep the risks you confirmed. List the ones you checked and cleared separately. Cite a real `file:line`, a search that finds nothing is still an answer, and never make up a caller or an API.
5. Prove the one fact. Write a script or test that runs the real code, run it, and paste what happened.
6. For a big or wide change, ask more than one model the same question (parallel subagents, or a second model) and merge the answers. Different models catch different real bugs.

## What to hand back

- **What it does.** What changed, including the part that isn't obvious.
- **The one fact it's safe because of.** State it, say which step you got it to, and show the proof. If you couldn't prove it, write unproven.
- **Risks.** Each names how it breaks, the `file:line`, how likely and how bad, and how to check. Paste the proof for the ones that matter.
- **Cleared.** What you checked and why it's fine.
- **Before you merge.** The cheapest test or repro that catches the real bug, including the script you wrote.

Cite real code, and strip anything private before it goes anywhere public.

**Reply:** the writeup above, with the one safety fact either proven or marked unproven.

## In GAIA

A diff can break a surface it never touched. Check these before calling the change safe:

- `libs/shared/ts/src` and `libs/shared/py` are consumed by web, mobile, desktop, and the bots. A shape change there is a five-surface change.
- API request and response types are generated from `apps/api/openapi.json` into `@gaia/shared/api/generated`. A Pydantic change that was not regenerated with `mise api:types` is a break, not a diff.
- SSE event shapes and tool-card payloads are read by web and mobile. A renamed field renders an empty card, not a type error.
- Postgres rows (JSONB columns especially), Redis keys, and ARQ job payloads outlive the deploy that wrote them. Check the readers in the worker, not only the API.
- Bot adapters (Discord, Slack, Telegram, WhatsApp, iMessage) normalize the same message shape. One adapter's assumption is not the contract.
- `config/design.tokens.json` is generated from `DESIGN.md`; a token rename breaks every app that consumes it.

The code-review-graph MCP tool `get_impact_radius` gives you the caller list. That is step 2 evidence, not the proof.
