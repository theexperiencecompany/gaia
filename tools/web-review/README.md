# Looking at the web app

Two jobs on one seeded API, one browser setup (`browser.mjs`) and one list of pages (`inventory.mjs`).

## Every screen against the design rules

`mise web:screens [--only /c,/todos]`, and `web-screens` in the merge queue. One production build and one load per
page: the window grows to the page so one picture holds it, the theme flips in place, everything is hovered at once,
and each distinct menu or window opens once.

| File | Holds |
|---|---|
| `rules.mjs` | what a right screen is, each theme judged alone |
| `planted.mjs` | every look that once shipped wrong; the run puts each back and fails if a rule misses it |
| `allowed.mjs` | looks that break a rule on purpose, with the reason |
| `windows.mjs` | windows whose button does not say it opens one, and pages that open on something else |
| `screens.mjs` | the run, and `<out>/screens/index.html` with every picture |

A new bug goes in `planted.mjs` first, red, then gets its rule.

## Before and after

Run from a GAIA checkout on a machine with spare CPU. One command per side:

```bash
cd tools/web-review
# SKIP_BROWSER_GC: without it Playwright deletes every other browser revision on the machine
PLAYWRIGHT_SKIP_BROWSER_GC=1 node_modules/.bin/playwright install chromium-headless-shell
bash run.sh before <v2-ref>   # seed API, build v2, discover states, capture twice, review.html
bash run.sh after  <v3-ref>   # build v3, capture twice, component change log, full review.html
bash run.sh report            # recompare + re-render only
```

What it does, in order (each step is its own script, runnable alone):

| Step | Script | |
|---|---|---|
| stack | `stack.sh` | worktree per side, local API (dev bypass, sim LLM) on :8100, `next build` with CI's public values, `next start` on :3210 (v2) / :3211 (v3) |
| seed | `seed.mjs` + `seed_notifications.py` | resets and seeds `review@gaia.local` (Pro, projects, 12 todos, 7 chats holding every chat tool card, 3 workflows, one published as a use case, 4 notifications) `onboarding@gaia.local` (not onboarded) and `leaving@gaia.local` (account being deleted) through the real API |
| inventory | `inventory.mjs` | every `page.tsx` under `apps/web/src/app`, dynamic segments bound to the prerender manifest (marketing) or the seed (app); unbindable pages listed as skipped with the reason |
| states | `discover.mjs` -> `states.json` | every Tab, Dropdown/Select/Popover/Accordion trigger, Modal-opening button and Tooltip, by ARIA role + accessible name, so the same state replays on both builds |
| capture | `capture.mjs` | 1440x900 and 390x844, fixed clock (seed + 1h), Asia/Kolkata, seeded `Math.random`, CSS motion frozen, writes blocked, third-party bytes replayed from a disk cache |
| compare | `compare.mjs` | pixels that differ between two runs of the same build are noise and are masked; the rest becomes changed regions |
| change log | `changelog.mjs` | per changed file: v2 parts -> v3 compound parts, and every prop remap with its `heroui-migration/decisions.json` / Button-table rule |
| page | `html.mjs` | `review.html`: before / after / diff / slider per route and state, filters by area and severity |

Artifacts land in `$REVIEW_OUT` (default `~/v3review/out`); `run.sh publish` serves it on `$PUBLISH_ADDR` (default 127.0.0.1; set a Tailscale or LAN address to share).
