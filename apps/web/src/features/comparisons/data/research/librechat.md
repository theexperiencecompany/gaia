# LibreChat — Competitive Research
Last updated: 2026-12-19
Sources:
- https://www.librechat.ai/
- https://www.librechat.ai/docs
- https://www.librechat.ai/docs/features/agents
- https://github.com/danny-avila/LibreChat
- https://github.com/danny-avila/LibreChat/blob/main/LICENSE
- Logo: https://librechat.ai/apple-touch-icon.png (180 px, the site's `<link rel="apple-touch-icon">`)

## Product Overview
LibreChat calls itself "The Open-Source AI Platform" that "brings together all your AI conversations in one unified, customizable interface" (homepage). The GitHub README says it "unifies all major AI providers in a single, privacy-focused interface". The homepage also says LibreChat is joining ClickHouse to power an open-source Agentic Data Stack. About 48.4k GitHub stars (2026-12-19).

## Licence
MIT License, "Copyright (c) 2026 LibreChat". Source: LICENSE file.

## Pricing
- The librechat.ai homepage lists no pricing and describes no managed or hosted plan or enterprise plan as of 2026-12-19. It offers a Try Demo link, a quickstart and local and remote install docs.
- Unknown: whether any paid support or hosted option exists. Kept out of the page apart from "not listed".

## Capabilities
- Providers: Anthropic (Claude), OpenAI, Google, AWS Bedrock, Azure, Ollama, DeepSeek and other local and remote providers; custom endpoints (e.g. Groq) per docs.
- Agents: no-code agent builder, Skills, Subagents, Handoffs; agents can pause to ask the user up to four questions; admins can require approval before certain tools run (agents docs).
- Scheduling: "Scheduled Chats start agent runs on a timer"; the Agents API lets other apps call agents and can be triggered by events from other systems (agents docs).
- MCP: tools from MCP servers configured by an admin or added by a user. Actions: OpenAPI spec converted into callable tools.
- Code interpreter: sandboxed execution in Python, Node.js, Go, C/C++, Java, PHP, Rust, Fortran (README).
- Files: chat with files; retrieval handled by a separate RAG API project (README). Web search, message search, artifacts, projects.
- Memory: agents can save, update and delete memories about the user; must be set up on the instance and allowed for the role (agents docs).
- Auth: OAuth2, SAML, LDAP, email login, two-factor (homepage, README).
- Deploy: Docker Compose, Helm charts, devcontainer; one-click Railway and Sealos (README); DigitalOcean and others in docs.
- Email and calendar: not described on the homepage, docs index or agents page. Treated as "not described".
