# AnythingLLM — Competitive Research
Last updated: 2026-12-19
Sources:
- https://anythingllm.com/
- https://anythingllm.com/cloud
- https://github.com/Mintplex-Labs/anything-llm
- https://docs.anythingllm.com/agent/overview
- https://docs.anythingllm.com/agent/usage/gmail-agent
- https://docs.anythingllm.com/agent/usage/google-calendar-agent
- https://docs.anythingllm.com/agent/usage/create-scheduled-job
- Logo: https://anythingllm.com/icon.png (200 px, the site's `<link rel="icon">`; no apple-touch-icon found)

## Product Overview
Homepage: "A private AI assistant that runs entirely on your computer", with a Mobile app ("A local-first AI agent for Android"), a Cloud option and a self-host multi-user deployment. GitHub README: "the all-in-one AI application that lets you build a private, fully-featured ChatGPT." About 69.4k stars, 7.9k forks (2026-12-19). Homepage features: Document Knowledge, Web Scraping and Search, Dynamic Model Selection, Background Jobs, Custom Agent Skills, Meeting Assistant (transcribes and summarizes meetings on the computer).

## Licence
MIT ("This project is MIT licensed", README).

## Pricing (as of 2026-12-19)
- Desktop: "Download Free" (homepage). Docker self-host: free (cloud page).
- Cloud, monthly billing: Basic $50/month (private instance, custom subdomain, RAG, agents; bring your own LLM API key); Pro $99/month (adds 72-hour support SLA, larger resources); Enterprise custom (on-premise, custom SLA, SSO, RBAC).
- Annual billing, trials: not stated on the page.
Source: https://anythingllm.com/cloud

## Capabilities
- RAG: chat with documents (PDF, TXT, DOCX) with citations (README).
- Agents: no-code agent builder, custom agents, Agent Flows, MCP compatibility (README, agent docs).
- Built-in agent skills (docs overview): Context Search, Web Browsing, Web Scraping, Save Files, List and Summarize Documents, Chart Generation, SQL Agent, File System Agent, Document Generation Agent, Gmail Agent, Google Calendar Agent, Outlook Agent, Create Scheduled Jobs.
- Gmail Agent: search (Gmail query syntax), read threads, create and send drafts, send and reply, mark read/unread, trash, archive, mailbox stats. Read-only actions run without approval; actions that could modify the inbox need approval. Setup is a Google Apps Script web app (no Google Cloud project or OAuth2 credentials). Needs v1.12.1+; single-user mode only; attachments limited to 20 MB.
- Google Calendar Agent: list/view calendars and events, Quick Add, Create Event (timed, all-day, recurring, guests), Update Event, RSVP. Modifying actions need approval. Same Apps Script setup; v1.12.1+; single-user mode only.
- Outlook Agent: listed in the overview; its page was not read, so no details are claimed.
- Scheduled Jobs: name, prompt, schedule, allowed tools; created in Settings or by the Create Scheduled Jobs skill (opt-in); single-user mode only.
- Multi-user Docker with permissioning, custom roles, embeddable chat widget (README).
- Built-in local LLM engine on CPU or GPU (README).
- Unknown: whether any email trigger starts an agent without a user or schedule prompt. Not stated; the page says only that jobs run on a schedule.

## Rechecked 2026-12-25
Status: Live. Cloud prices were quoted, the new Desktop Pro subscription and Telegram bot were missing, and GAIA cells named an integration count.

- Gmail Agent needs approval for changes. "any actions that could potentially modify your inbox in any way will ask for approval" (https://docs.anythingllm.com/agent/usage/gmail-agent)
- Calendar skill is single-user only. "This skill is only available in single-user mode. It will not be visible in multi-user mode." (https://docs.anythingllm.com/agent/usage/google-calendar-agent)
- Scheduled Jobs are single-user only. "Note: It is also only available in single-user mode" (https://docs.anythingllm.com/scheduled-jobs/overview)
- Telegram bot connector exists. "Connect your AnythingLLM instance to Telegram so you can chat with your workspaces from any device." (https://docs.anythingllm.com/channels/telegram)
- MIT licence. "MIT Licensed. Open Source." (https://anythingllm.com)
- Cloud has Basic, Pro and Enterprise plans. "Premium service package, customization, and on-premise support." (https://anythingllm.com/pricing)
- Desktop stays free; Pro is optional. "AnythingLLM Desktop will and forever will be free to use for 99% of our features." (https://docs.anythingllm.com/pro/overview)
- Android app. "AnythingLLM Mobile (Android) is open source!" (https://raw.githubusercontent.com/Mintplex-Labs/anything-llm/master/README.md)
