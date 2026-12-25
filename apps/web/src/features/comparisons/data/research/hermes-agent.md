# Hermes Agent (Nous Research) - Competitive Research
Last updated: 2026-12-19
Sources:
- https://hermes-agent.nousresearch.com (official site, plans)
- https://hermes-agent.nousresearch.com/docs/ (docs home)
- https://hermes-agent.nousresearch.com/docs/user-guide/messaging (messaging gateway)
- https://github.com/NousResearch/hermes-agent (README; raw README fetched)
- https://raw.githubusercontent.com/NousResearch/hermes-agent/main/LICENSE
- https://nousresearch.com
Existence check: the official site, docs and a GitHub repo under the NousResearch organisation all exist and are current (site announces "Hermes Mobile is live" on iOS and Android). Confirmed as a real current product.
Logo: https://github.com/NousResearch.png (organisation avatar, 400 px; the site icon at web-assets.nousresearch.com is 48 px and the Google favicon is 48 px)

## Product Overview
README: "The self-improving AI agent built by Nous Research. It's the only agent with a built-in learning loop: it creates skills from experience, improves them during use, nudges itself to persist knowledge, searches its own past conversations, and builds a deepening model of who you are across sessions." Use any model (Nous Portal, OpenRouter, OpenAI, own endpoint, others), switch with `hermes model`.
- Interfaces: terminal UI (CLI), Hermes Desktop (Windows, macOS), Hermes Web (always-on cloud agent), Hermes Mobile (iOS and Android, site banner), messaging gateway.
- Messaging gateway (docs): Telegram, Discord, Slack, WhatsApp, Signal, SMS, Email, Home Assistant, Mattermost, Matrix, DingTalk, Feishu/Lark, WeCom, Weixin, BlueBubbles (iMessage), QQ, Yuanbao, Microsoft Teams, LINE, ntfy, or a browser. One background gateway process handles sessions, cron jobs and voice messages. Here Email is a channel for chatting with Hermes.
- Scheduled automations: built-in cron scheduler with delivery to any platform, in natural language, "running unattended".
- Memory: agent-curated persistent memory, FTS5 session search with LLM summarization, Honcho user modeling; skills created and improved by the agent (agentskills.io compatible).
- Tools: 60+ built-in tools, MCP integration, subagents, web search, browser automation, voice mode.
- Runs: local, Docker, SSH, Modal, Daytona, Vercel Sandbox terminal backends; a $5 VPS up to a GPU cluster.
- Install: `curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash` (Linux, macOS, WSL2), PowerShell installer for Windows, Termux APT repo for Android.

## Licence
MIT (README badge and LICENSE file, "Copyright (c) 2025 Nous Research").

## Pricing (hermes-agent.nousresearch.com, read 2026-12-19; plans managed in Nous Portal)
- Free: $0, pay as you go, free models only.
- Plus: $20/month. Shared usage, free and paid models, one cloud agent (4 GB RAM, 25 GB disk).
- Super: $100/month. 5x Plus usage, 4 GB RAM, 100 GB disk.
- Ultra: $200/month. 10x Plus usage, 8 GB RAM, 100 GB disk.
- Running the open-source agent yourself with your own model keys is also possible per the install docs.

## Capabilities relevant to GAIA's angle
- Gmail inbox triage, Google Calendar management, todos app integrations, daily briefing (as a built-in feature): not stated on the pages read as of 2026-12-19. Cron-scheduled "daily reports ... briefings" are described generically. Integrations can be added through MCP and skills.
- Approval model for actions: not read.

## Rechecked 2026-12-25
Status: Live. The page said Hermes had no calendar or email support; it now has Gmail and Calendar connectors, a morning brief, cloud hosting and phone apps, and rival prices were quoted.

- Hosted Gmail and Calendar connectors exist. "The hosted Gmail, Google Calendar, Drive, Docs, Sheets, Slides and Tasks connectors cover the same ground" (https://hermes-agent.nousresearch.com/docs/user-guide/skills/bundled/productivity/productivity-google-workspace)
- A daily brief procedure covers urgent mail. "daily/morning brief procedure: schedule + conflicts + meeting prep + urgent mail from Gmail and Calendar." (https://hermes-agent.nousresearch.com/docs/user-guide/skills/bundled/productivity/productivity-google-workspace)
- It confirms before sending. "Never send email, create/delete calendar events, delete Drive files, share files, or modify Docs/Sheets without confirming with the user first." (https://hermes-agent.nousresearch.com/docs/user-guide/skills/bundled/productivity/productivity-google-workspace)
- Jobs can fire on external events. "fire on external events" (https://hermes-agent.nousresearch.com/docs/user-guide/features/cron)
- Mobile apps on iOS and Android. "Hermes Mobile is now live on iOS and Android" (https://hermes-agent.nousresearch.com)
- Cloud agent is offered. "An always-on Hermes in the cloud. It keeps working when your laptop is closed" (https://hermes-agent.nousresearch.com)
- Plans and MIT. "Prefer to run it yourself? Hermes Agent is free and open source under the MIT license." (https://hermes-agent.nousresearch.com)
- 60+ built-in tools. "60+ built-in tools and how to configure them" (https://hermes-agent.nousresearch.com/docs)
