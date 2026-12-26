# Dify - Competitive Research
Last updated: 2026-12-19
Sources:
- https://dify.ai
- https://dify.ai/pricing
- https://github.com/langgenius/dify (README)
- https://raw.githubusercontent.com/langgenius/dify/main/LICENSE
Logo: https://github.com/langgenius.png (organisation avatar, 460 px; dify.ai only exposes an SVG favicon and the Google favicon is 64 px)

## Product Overview
Dify (LangGenius, Inc.) is an AI agent and workflow building platform. dify.ai headline: "AI Agent Management Platform that Puts You in Control". README: "Use Dify's open-source visual editor to connect models, tools, and data. Publish a web app or API." Parts: Workflow Studio (visual canvas; run on a schedule or via webhook triggers; human review pause), Agents with skills, tools, MCP servers and a sandbox, Knowledge Pipeline (RAG), Plugins/Marketplace for model providers, tools and MCP integrations, publishing as web app, API, embed or MCP tool, logs and monitoring (Opik, Langfuse, Arize Phoenix).
Deployment options on dify.ai: Dify Cloud (managed), Dify Enterprise (self-host or VPC; SSO/SAML, RBAC, audit logs, SOC 2 Type II, ISO 27001), Community Edition (self-host with Docker; homepage says "163K+ stars on GitHub").
Self-host requirements (README): at least 2 CPU cores and 4 GiB RAM, Docker, Docker Compose v2.35.0+, OpenSSL.
Dify is a builder: the examples are support-ticket replies, document-to-social-posts, RAG support bots, translation prompts. No ready-made personal inbox or calendar assistant is described on dify.ai or the README; such an assistant would be built from workflows, agents and plugins.

## Licence
LICENSE file: "Dify is licensed under a modified version of the Apache License 2.0, with additional conditions": (a) no multi-tenant service (one tenant = one workspace) without written authorization, (b) the logo and copyright information in the frontend console and apps may not be removed. Contributors agree the producer may change the licence. The README calls it the "Dify Open Source License ... based on Apache 2.0 with additional conditions"; dify.ai's Community card says "Source-available" and "Apache-2.0-derivative license".

## Pricing (dify.ai/pricing, read 2026-12-19)
- Dify Cloud Sandbox: free (500 app runs/month, 200 AI credits total, 1 team member, 5 apps).
- Professional: $590 per workspace per year billed annually (jsonLd lists $59 per workspace per month); 5,000 AI credits/month, 3 team members, 50 apps.
- Team: $1590 per workspace per year (jsonLd $159/month); 10,000 AI credits/month, 50 team members, 200 apps.
- Enterprise: custom (self-host/VPC, SSO, commercial licence authorization).
- Community (self-hosted): free; "for open-source enthusiasts, individual developers, and non-commercial projects"; single workspace.

## Rechecked 2026-12-25
Status: Live. Rival prices were quoted and GAIA cells named an integration count and missed Slack and Discord.

- License is modified Apache 2.0. "Dify is licensed under a modified version of the Apache License 2.0" (https://raw.githubusercontent.com/langgenius/dify/main/LICENSE)
- Multi-tenant use needs a commercial license. "you may not use the Dify source code to operate a multi-tenant environment." (https://raw.githubusercontent.com/langgenius/dify/main/LICENSE)
- Community edition is called source-available. "Source-available. Self-host with Docker." (https://dify.ai)
- Free Sandbox cloud plan. "500 app runs / month" (https://dify.ai/pricing)
- Self-host needs 2 cores and 4 GiB. "You need at least 2 CPU cores and 4 GiB of RAM" (https://raw.githubusercontent.com/langgenius/dify/main/README.md)
- Schedules, webhooks and human review. "Run workflows on a schedule or trigger them with a webhook." (https://raw.githubusercontent.com/langgenius/dify/main/README.md)
- Agents connect MCP servers. "Give it skills and connect MCP servers or your own APIs." (https://raw.githubusercontent.com/langgenius/dify/main/README.md)
- Agent memory is per conversation. "a new conversation starts fresh." (https://docs.dify.ai/en/self-host/use-dify/build/new-agent/overview)
