# Aziru — Competitive Research
Last updated: 2026-12-19
Sources:
- https://aziru.email/ (official site; amarnai.com 301-redirects here)
- https://aziru.email/pricing
- https://github.com/aziruhq/aziru (README; GitHub API: AGPL-3.0, 10 stars, last push 2026-10-06, description "Open-source, self-hostable AI email triage assistant for Gmail")
- Logo: https://www.google.com/s2/favicons?domain=aziru.email&sz=128

## Product Overview
Aziru is an AI email triage tool for Gmail and Outlook. It sorts old and new mail into folders the user defines (labels in Gmail, categories in Outlook), summarizes threads and drafts replies for review, never sending them. Works through a web app (app.aziru.email) and a Chrome extension. Team features: assign a thread to an owner, comments. Site says it passed Google's security review (CASA). Open source under AGPL-3.0; the README says Gmail-first with Outlook read-only in beta. Status: current (copyright 2026).

## Pricing (pricing page, read 2026-12-19)
- Apprentice (Free): $0, 1 person, 50 threads sorted/month, 3 reply drafts/month, up to 12 plan nodes.
- Scribe: $5/workspace/month billed annually, up to 2 people, 5,000 threads/month, 200 drafts (pooled), 14-day trial.
- Pharaoh: $12/workspace/month billed annually, up to 3 people, 10,000 threads/month, 500 drafts (pooled), 14-day trial.
- Monthly-billing prices not shown. Self-hosting every tier is free (AGPL-3.0), community support only.
Source: https://aziru.email/pricing

## Key Capabilities
- Models: hosted uses "a leading AI model"; self-hosted any OpenAI-compatible provider or local Ollama.
- Self-host: Docker and Docker Compose (web, API, worker, Postgres, Redis).
- Calendar, tasks, workflow triggers, chat apps: not stated on aziru.email as of 2026-12-19.

## Rechecked 2026-12-25
Status: Live. The page quoted Aziru prices and gave a GAIA integration count; the rival's features checked out.

- Aziru works with Gmail and Outlook. "Aziru works with both Gmail and Outlook" (https://aziru.email/)
- Outlook is beta and read-only per the repo. "Gmail-first AI email triage assistant, with read-only Outlook support in beta." (https://github.com/aziruhq/aziru)
- Aziru never sends or deletes. "can never send, delete, or move your mail" (https://aziru.email/)
- Free plan sorts 50 threads a month. "50 threads sorted / month" (https://aziru.email/pricing)
- Paid plans have a 14-day trial. "Start 14-day trial" (https://aziru.email/pricing)
- Open source under AGPL-3.0, self-host free. "Aziru is open source under AGPL-3.0." (https://aziru.email/pricing)
- Extension side panel next to Gmail and Outlook. "the extension puts Aziru in a side panel next to Gmail and Outlook" (https://aziru.email/)
- Self-hosting is community supported. "Self-hosting is free and unsupported, with community support available on GitHub." (https://aziru.email/)
