# Jevmail — Competitive Research
Last updated: 2026-12-19
Sources:
- https://github.com/fazlerocks/jevmail (README; GitHub API: MIT, 113 stars, last push 2026-09-19)
- https://github.com/hwong103/jevmail (a separate, unrelated prototype with the same name; not used for claims)
- Logo: https://github.com/fazlerocks.png?size=128 (author avatar; the project has no site or logo of its own)

## Product Overview
Jevmail is an open-source (MIT) AI email triage app for Gmail by GitHub user fazlerocks. It describes itself as an independent side project, not affiliated with TypeSafe AI, Vercel or Google. It has no website of its own; the GitHub repo is the official source. Status: repo last pushed 2026-09-19. Not confirmed as a company product.

## Pricing
No pricing page. Free to run under MIT. The Jev model is free on Vercel AI Gateway's free tier (5 calls per 5-minute window); buying any credits removes the limit; README says 1,000 emails sort in about a minute for around 3 cents.
Source: https://github.com/fazlerocks/jevmail

## Key Capabilities
- Sorts mail into Needs reply, Updates, Promos, Sales, Spam with 1 to 5 urgency; shows top two probabilities; user corrections stored.
- Uses Jev (TypeSafe AI "System One" decision model, released September 2026 per README) via Vercel AI Gateway.
- Read-only: only the gmail.readonly scope; cannot label, archive or send.
- Runs locally (Next.js 16, Auth.js, Drizzle + SQLite); needs Node.js 22.18+, pnpm, Google Cloud OAuth client, Vercel Gateway key. Message text (sender, subject, trimmed body) is sent to Jev through the Gateway.
- Gmail only; keyboard shortcuts (j, k, e, o).
- Calendar, tasks, workflows, hosted version: not stated in the README as of 2026-12-19.

## Rechecked 2026-12-25
Status: Live. The rival claims checked out against the README; only a GAIA integration count was wrong.

- Five trays with a 1 to 5 urgency score. "with a 1–5 urgency score" (https://raw.githubusercontent.com/fazlerocks/jevmail/main/README.md)
- About a minute and 3 cents for 1,000 emails. "1,000 emails sort in about a minute for around 3 cents." (https://raw.githubusercontent.com/fazlerocks/jevmail/main/README.md)
- Read-only Gmail scope. "Jevmail asks Google for a single scope, `gmail.readonly`." (https://raw.githubusercontent.com/fazlerocks/jevmail/main/README.md)
- Independent side project. "Jevmail is an independent side project." (https://raw.githubusercontent.com/fazlerocks/jevmail/main/README.md)
- Needs Node 22.18+ and pnpm. "You need Node.js 22.18+ and pnpm, a Google account, and a Vercel account." (https://raw.githubusercontent.com/fazlerocks/jevmail/main/README.md)
- Free tier limit on the Gateway. "Jev is free on the Gateway's free tier, which allows 5 calls per 5-minute window." (https://raw.githubusercontent.com/fazlerocks/jevmail/main/README.md)
- MIT licensed. "MIT license" (https://github.com/fazlerocks/jevmail)
