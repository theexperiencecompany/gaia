# DaMail — Competitive Research
Last updated: 2026-12-19
Sources:
- https://damail.app/ (official site)
- https://github.com/gopkg-dev/damail (README, GitHub API metadata: MIT, 264 stars, last push 2026-12-12)
- https://damail.app/docs/
- Logo: https://www.google.com/s2/favicons?domain=damail.app&sz=128

## Product Overview
DaMail is an open-source (MIT), self-hosted mail hub. It syncs every mailbox the user owns into one place and adds AI triage and automation. AI agents get scoped, auditable access through MCP and a REST API. Runs as one Node.js service with PostgreSQL, shipped as a multi-arch Docker image, installed with `curl -fsSL https://damail.app/install.sh | sh`. Status: active (release/commit activity 2026-12-12).

## Pricing
Not stated on damail.app or the README as of 2026-12-19. It is MIT-licensed software the user self-hosts; costs are the user's own server and model provider. No hosted plan is described.
Source: https://github.com/gopkg-dev/damail

## Key Capabilities
- Mailboxes: Gmail, Outlook, iCloud, QQ Mail, NetEase 163, Tencent and Alibaba business mail, any IMAP server; real-time sync, threading, search.
- AI (off by default): category, priority, needs-reply, summary, extracted info, label suggestions, natural-language search, chat assistant citing sources, translation. Models: Claude, OpenAI, any OpenAI-compatible API, local model.
- Agents: MCP server and REST API, scoped API keys (read, organize, draft, send, automation), OAuth for ChatGPT; agent-written mail waits for approval by default; with `send`, mail goes after SEND_DELAY_SEC (10 s default), undoable; OAuth sends capped at 10/hour by default.
- Automation: inbox rules with AI conditions and dry runs, notifications (Bark, WeCom, DingTalk, Feishu, Telegram, webhook), daily/weekly reports, follow-up reminders, awaiting-reply tracking, subscription unsubscribe.
- Calendar / task management: not stated in the README as of 2026-12-19.
- Hosted version: not described.
Source: https://github.com/gopkg-dev/damail

## Logo
Google favicon service URL above (site has no apple-touch-icon fetched).

## Rechecked 2026-12-25
Status: Live. The page was close; it missed that DaMail pulls to-dos from mail and installs as an app, and gave a GAIA integration count.

- DaMail is a self-hosted mail hub for all mailboxes. "DaMail is a self-hosted mail hub. It syncs every mailbox you own into one place and adds AI triage and automation." (https://github.com/gopkg-dev/damail)
- It pulls out to-dos and bills. "It can sort mail, set priority, write summaries and pull out codes, bills and to-dos." (https://github.com/gopkg-dev/damail)
- AI is off by default. "AI is off by default." (https://github.com/gopkg-dev/damail)
- Agent mail waits for approval by default. "By default, mail an agent writes waits for your approval." (https://github.com/gopkg-dev/damail)
- Notification targets include Telegram, Web Push and webhooks. "notifications to Bark, WeCom, DingTalk, Feishu, Telegram, Web Push (UnifiedPush) or a webhook" (https://github.com/gopkg-dev/damail)
- MIT licensed. "MIT license" (https://github.com/gopkg-dev/damail)
- Installs as an app with desktop notifications. "Install as an app With desktop notifications" (https://damail.app/)
- MCP and REST API access. "AI agents get safe access through MCP and a REST API" (https://damail.app/docs)
