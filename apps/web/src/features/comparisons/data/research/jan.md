# Jan - Competitive Research
Last updated: 2026-12-19
Sources:
- https://www.jan.ai (homepage: "Meet Jan", "Your personal intelligence. Run any model, your way.")
- https://www.jan.ai/docs/desktop (overview)
- https://www.jan.ai/docs/agent (Jan Agent overview)
- https://github.com/janhq/jan (README, licence)
- https://raw.githubusercontent.com/janhq/jan/main/LICENSE
Logo: https://github.com/janhq.png (organisation avatar, 460 px; jan.ai exposes no apple-touch-icon in its HTML and the Google favicon is 48 px)

## Product Overview
Jan is an open-source desktop app from Menlo Research (jan.ai footer) to download and run LLMs locally with full control and privacy. README features: local models (Llama, Gemma, Qwen, GPT-oss and others from HuggingFace), cloud providers (OpenAI, Anthropic, Mistral, Groq, MiniMax and others), custom assistants, an OpenAI-compatible local server at localhost:1337, MCP integration, "everything runs locally when you want it to".
Installs on Windows 10+, macOS 13.6+ and Linux (README system requirements). Homepage shows "7.4M+ downloads" and a v0.8.8 release banner.
Docs overview describes: Jan Desktop, Jan Web (browser alternative to chatgpt.com), Jan Server (local OpenAI-compatible API), Jan Models, Jan CLI, Cowork (Preview, "files, commands, and web research") and Agents ("read files, manage calendars, and take actions via WhatsApp, Discord, or Slack"). Jan Agent (docs/agent) is a terminal agent that reads and edits files, runs commands and searches the web; `jan --safe` asks approval before writes, shell commands and MCP tool calls.
Quickstart: "no account needed".

## Licence
Apache 2.0 (README "License" section; LICENSE file "Copyright 2025 Menlo Research"). The jan.ai docs state "Open source: Apache 2.0 licensed".

## Pricing
No price is stated on the jan.ai pages read as of 2026-12-19. Cloud model use goes through the user's own provider accounts (README lists providers).

## Capabilities relevant to GAIA's angle
- Email triage and inbox automation: not stated on jan.ai as of 2026-12-19.
- Calendar: docs overview says agents can "manage calendars"; no detail on which calendars or how.
- Todos, daily briefing, long-term memory of people and plans: not stated on pages read (Jan Agent docs list "Memory" and "Goals & Todos" page titles in the sidebar; contents not read).

## Rechecked 2026-12-25
Status: Live. Jan was said to have no memory and no stated price; its agents keep memories and jan.ai calls it free, and GAIA cells named an integration count.

- Jan is free and open source. "Free & Open source" (https://jan.ai)
- Apache 2.0. "Apache 2.0 - Because sharing is caring." (https://github.com/janhq/jan)
- Docs say agents manage calendars. "read files, manage calendars, and take actions via WhatsApp, Discord, or Slack." (https://docs.jan.ai/desktop)
- Cowork stores memories. "Facts such as project decisions, preferences, and constraints, stored in agent-workspace/memory ." (https://docs.jan.ai/desktop/cowork)
- App memory is coming soon. "Memory Coming Soon" (https://jan.ai)
- Jan Web runs in the browser. "Jan in the browser" (https://docs.jan.ai/desktop)
- No account needed. "chat with AI in minutes" (https://docs.jan.ai/desktop)
