# Inbox Zero — Competitive Research
Last updated: 2026-12-19
Sources:
- https://www.getinboxzero.com
- https://www.getinboxzero.com/pricing
- https://docs.getinboxzero.com
- https://github.com/elie222/inbox-zero
- https://raw.githubusercontent.com/elie222/inbox-zero/main/LICENSE
- Logo: https://www.google.com/s2/favicons?domain=getinboxzero.com&sz=128 (no apple-touch-icon found in the homepage HTML)

## Product Overview
Inbox Zero describes itself as an open-source AI email assistant for Gmail and Outlook that triages the inbox. Every plan includes the email app on web, desktop and iPhone. It also works from Slack or Telegram. Agent connections through MCP are mentioned on the homepage.

## Capabilities (as of 2026-12-19)
- Plain-English rules for how email is handled; default rules tuned in onboarding (docs).
- Emails that need a response get a "To Reply" label and a draft reply in the drafts folder; other mail is sorted by category and marketing and cold email are archived (docs).
- Bulk unsubscribe, bulk archive, cold email blocker, email analytics, pre-meeting briefings, Reply Zero tracking (homepage, GitHub).
- Plus plan adds an AI meeting notetaker, Slack integration, app integrations, email digests, attachment auto-filing and an unlimited knowledge base. Professional adds team analytics, priority support and onboarding manager. Enterprise: SSO, SCIM, on-premise deployment.
- Docs describe drafts waiting for review; the docs page does not state whether the assistant ever sends on its own.

## Pricing (pricing page, 2026-12-19)
- Starter $25/user/month billed monthly, $20 billed annually ($240/yr). Plus $35 / $28. Professional $50 / $40. Enterprise custom.
- Each plan includes 2 email accounts per user; extra accounts cost more. 7-day free trial on every plan. No free tier listed.

## Self-hosting and licence
- Self-hosting via Docker and Node.js 24+, `npx @inbox-zero/cli setup` (GitHub README).
- LICENSE is AGPL-3.0 with additional terms: commercial monetization of the software itself needs written permission, and organizations with five or more business users need an enterprise licence (LICENSE file). Personal, educational and research use and fewer than five business users are exempt.
- Web and desktop (Electron) apps are open source; the iOS app is "not open source yet" (README).
- GitHub shows 13.4k stars (2026-12-19).

## Not stated
- Calendar event management, scheduled or event-triggered workflows across other apps, voice: not stated on the pages fetched.
