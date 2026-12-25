# Khoj — Competitive Research
Last updated: 2026-12-19
Sources:
- https://khoj.dev/
- https://app.khoj.dev/ (shutdown notice)
- https://github.com/khoj-ai/khoj
- https://docs.khoj.dev/
- https://docs.khoj.dev/features/automations
- https://docs.khoj.dev/get-started/setup
- https://agenticindex.io/vendors/khoj (secondary; used only to find the app.khoj.dev notice, which confirms the date)
- Logo: https://khoj.dev/favicon.png (203 px, the site's `<link rel="icon">`; no apple-touch-icon found)

## Status (important)
Khoj Cloud, the hosted service at app.khoj.dev, was shut down. The notice at app.khoj.dev is dated April 15, 2026 and says: "We made the difficult decision to shut down the hosted service." The team is shifting focus to Open Paper and Pipali. Khoj stays open source and can be self-hosted. khoj.dev now describes the company as an applied AI company with three products: Open Paper (research workbench), Pipali (Beta, desktop AI co-worker) and the Khoj app. The docs setup page and docs home still link to Khoj Cloud and do not mention the shutdown (stale as of 2026-12-19). The page is framed as "Khoj alternative".

## Product Overview
GitHub README: "Your AI second brain. Self-hostable." and "a personal AI app to extend your capabilities", scaling from on-device to enterprise. 38.5k stars, 2.6k forks.

## Licence
AGPL-3.0 (GitHub README).

## Pricing
- Self-host: no licence fee; user pays own hosting and any commercial model API keys (docs setup: keys for OpenAI, Anthropic or Gemini only needed for commercial models).
- Hosted: none since the April 15, 2026 shutdown. khoj.dev lists no prices as of 2026-12-19. The README mentions enterprise cloud, on-premises or hybrid availability; whether that is still offered is not stated, so the page does not claim it.

## Capabilities
- Chat with local or online LLMs (llama3, qwen, gemma, mistral, gpt, claude, gemini, deepseek).
- Answers from the internet and files: PDF, Markdown, Notion, Word, org-mode; advanced semantic search.
- Custom agents (knowledge, persona, chat model, tools); deep research.
- Automations: scheduled queries at set time and frequency, results emailed; self-hosters must configure Resend and authentication (docs/features/automations).
- Clients: browser, Obsidian, Emacs, desktop, phone, WhatsApp; image generation, voice (README).
- Self-host: Docker (Compose) or pip with Python 3.10 to 3.12; 8 GB RAM and 5 GB free disk for offline chat; 16 GB VRAM recommended.
- Email triage, calendar management: not described on khoj.dev or the docs pages read. Treated as "not described".

## Rechecked 2026-12-25
Status: Live. Khoj 2.0 memory and MCP support and its maintenance mode were missing, and WhatsApp was tied to the closed Cloud.

- Khoj Cloud was shut down. "We made the difficult decision to shut down the hosted service." (https://app.khoj.dev)
- Khoj is in maintenance mode. "Project status: Khoj is now in maintenance mode" (https://github.com/khoj-ai/khoj/releases)
- Khoj 2.0 adds long-term memory. "Khoj remembers helpful context across conversations out of the box" (https://github.com/khoj-ai/khoj/releases)
- Khoj 2.0 adds MCP. "Hook up Model Context Protocol servers in Admin so Khoj can use your own tools during research." (https://github.com/khoj-ai/khoj/releases)
- Self-hosters can use SMTP for automation emails. "Bring your own SMTP server for email magic links and automation emails" (https://github.com/khoj-ai/khoj/releases)
- WhatsApp with your own data needed Khoj Cloud. "you need to setup a Khoj Cloud account and connect your WhatsApp account to it." (https://docs.khoj.dev/clients/whatsapp)
- AGPL licence. "AGPL-3.0 license" (https://github.com/khoj-ai/khoj)
