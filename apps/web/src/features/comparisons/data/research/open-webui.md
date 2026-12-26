# Open WebUI — Competitive Research
Last updated: 2026-12-19
Sources:
- https://openwebui.com/
- https://github.com/open-webui/open-webui
- https://raw.githubusercontent.com/open-webui/open-webui/main/LICENSE
- https://docs.openwebui.com/
- https://docs.openwebui.com/features
- Logo: https://openwebui.com/favicon.png (512 px, from the site's `<link rel="icon">`; no apple-touch-icon found)

## Product Overview
Open WebUI is a self-hosted AI platform; the GitHub README calls it "an extensible, easy-to-use, self-hosted platform built to run entirely offline". It connects to Ollama and OpenAI-compatible APIs, and openwebui.com also lists Anthropic. Homepage tagline: "The freedom AI stack". Active and current: © 2026 on the site, about 161.4k GitHub stars and 23.4k forks, and the homepage cites 544M+ downloads and 561K+ community members (as of 2026-12-19).

## Install
- Python: `pip install open-webui` or `uvx`, then `open-webui serve` (port 8080).
- Docker: `ghcr.io/open-webui/open-webui:main` (also `:slim`, `:cuda`, `:ollama`, `:dev`).
- Desktop builds for macOS, Windows and Linux. "No account required" (homepage).
Source: GitHub README, openwebui.com.

## Licence
Custom "Open WebUI License", structured like BSD 3-Clause with a branding restriction (Section 4): licensees may not alter, remove, obscure or replace "Open WebUI" branding. Exceptions: 50 or fewer individual people with direct access within any rolling 30 days; prior written permission; or an executed enterprise license. Removing branding outside these is a material breach. The README says earlier contributions remain under their original licences. The page avoids calling it open source or not; it describes the licence terms only.
Source: LICENSE file, GitHub README.

## Pricing
- No prices listed on openwebui.com as of 2026-12-19.
- Enterprise offering: SSO, role-based access control, audit logs, data residency, on-premises or air-gapped deployment; reached through a sales contact link.
Source: https://openwebui.com/

## Capabilities (docs.openwebui.com/features, 2026-12-19)
- Knowledge and documents: ask questions about documents, build a knowledge base (page does not use "RAG").
- Tools and MCP: tools, MCP and OpenAPI servers (mcpo proxies MCP to OpenAPI).
- Automations: run prompts on a schedule or from a webhook.
- Memory: model remembers things about the user.
- Channels: team chat with models in the conversation.
- Users and access: roles, groups, permissions; SSO (Google, Microsoft, OIDC, LDAP, SCIM).
- Functions: pipes, filters and actions.
- Calendar: "a calendar that models and reminders can use". The page does not say it syncs with Google or Outlook.
- Notes: linked notes with AI help and version history.
- Agents: Open Terminal gives an agent a terminal and filesystem; Terminals adds per-user environments (Enterprise); Agent Client Protocol mentioned.
- Email: not mentioned on the features page. Unknown: whether any built-in inbox triage exists. Kept out of the page except as "not mentioned".

## Rechecked 2026-12-25
Status: Live. The calendar row missed two-way CalDAV sync, and GAIA text named an integration count.

- Calendar syncs CalDAV both ways. "Changes sync both ways. Events you create or edit here" (https://docs.openwebui.com/features/calendar)
- No two-way Google sync. "Not both ways. Open WebUI connects to CalDAV servers with a username and password" (https://docs.openwebui.com/features/calendar)
- Automations run on schedules or webhooks. "Triggers are one or more schedules and one optional webhook ." (https://docs.openwebui.com/features/automations)
- Memory can be edited and deleted. "You can add, edit and delete memories there" (https://docs.openwebui.com/features/memory)
- About 162k stars. "162.0k stars" (https://github.com/open-webui/open-webui)
- Branding rule lifts at 50 users. "If at most 50 people have direct access to your deployment in any rolling 30-day period, you may change its branding." (https://docs.openwebui.com/license)
- Desktop app. "Download the native desktop app for macOS, Windows, and Linux." (https://github.com/open-webui/open-webui)
