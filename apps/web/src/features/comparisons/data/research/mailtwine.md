# Mailtwine — Competitive Research
Last updated: 2026-12-19
Sources:
- https://mailtwine.com/ (official site)
- https://mailtwine.com/open-source/
- Logo: https://mailtwine.com/content/images/2026/07/apple-touch-icon.png (apple-touch-icon in the site's HTML)

## Product Overview
Mailtwine is an AI email assistant for individuals and teams in open beta (no waitlist), copyright 2026. Founded by Nitai, who also built Helpmonks; the site says it is built by the team behind Razuna, Streamient, Managani, Helpmonks and Typerelay.

## Pricing
$0 during beta: "Every feature. No plan limits. $0." Early-bird pricing for beta users promised at launch; no launch prices or paid plan amounts listed as of 2026-12-19.
Source: https://mailtwine.com/ and https://mailtwine.com/open-source/

## Key Capabilities
- Prioritizes mail by urgency, customer, SLA, owner and next action; drafts replies with a team approval step; follow-up tracking; plain-language routing rules.
- Does not send by default; admins can approve an exact rule version for limited auto-send; changing the rule revokes approval.
- Chrome extension in Gmail, Outlook, Fastmail and Helpmonks (separate from mailbox sync); MCP-compatible client access over OAuth.
- Mailboxes: Google Workspace (tenant OAuth or service-account delegation), Outlook.com and Microsoft 365, Fastmail (JMAP), Helpmonks, any IMAP with SMTP.
- Hosting: hosted managed beta only. Self-hosting planned after beta; code to be released under AGPLv3 when beta ends; nothing open source yet, no public production repository.
- Calendar and task features: not stated on mailtwine.com as of 2026-12-19.

## Rechecked 2026-12-25
Status: Live. The page was close; it quoted a price figure, missed the terminal app and gave a GAIA integration count.

- Mailtwine is in open beta. "Mailtwine is now in open beta." (https://mailtwine.com/)
- Free during beta with no plan limits. "Every feature. No plan limits." (https://mailtwine.com/pricing)
- Self-hosting and AGPL are planned for v1. "An AGPL release and self-hosting are planned for v1; they are not available claims today." (https://mailtwine.com/llms.txt)
- Works with Google, Microsoft, Fastmail, Helpmonks and IMAP. "Fastmail through JMAP, Helpmonks through its native API, or any standard IMAP mailbox with SMTP for sending." (https://mailtwine.com/)
- MCP clients connect over OAuth. "MCP-compatible clients connect over OAuth for mail search, summaries, draft suggestions, routing, and approval review." (https://mailtwine.com/)
- No sending without approval by default. "Not by default. Mailtwine drafts and routes for review." (https://mailtwine.com/)
- Has a terminal interface. "The TUI supports macOS and Linux and signs in through browser OAuth." (https://mailtwine.com/features/)
