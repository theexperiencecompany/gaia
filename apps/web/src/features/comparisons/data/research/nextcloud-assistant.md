# Nextcloud Assistant - Competitive Research
Last updated: 2026-12-19
Sources:
- https://nextcloud.com/assistant/
- https://nextcloud.com/pricing/
- https://nextcloud.com/blog/first-open-source-ai-assistant/ (page loaded; body not read beyond the site navigation)
- https://docs.nextcloud.com/server/latest/admin_manual/ai/app_assistant.html (admin manual navigation: Assistant, Context Chat, Context Agent, local llm2 and Whisper apps)
- https://raw.githubusercontent.com/nextcloud/assistant/main/README.md
- https://raw.githubusercontent.com/nextcloud/server/master/COPYING
Logo: https://github.com/nextcloud.png (organisation avatar, 460 px; nextcloud.com's favicon is only 32 px and its HTML exposes no apple-touch-icon)

## Product Overview
Nextcloud Assistant is the AI assistant built into Nextcloud Hub, the self-hostable groupware and collaboration platform (Files, Talk, Groupware with Calendar, Contacts and Mail, Office). nextcloud.com/assistant: "The first local AI assistant built into a collaboration platform", "integrated across Nextcloud Hub, summarizing email discussions, offering suggestions while writing a document and translating chat messages". Opened with a button at the top right.
Features listed on the page:
- AI agency features: "gather information from various apps and perform actions for you, such as creating events in Nextcloud Calendar or reading and sending messages in Nextcloud Talk. You can also schedule tasks in advance and set up recurring prompts like a morning briefing." Also "book meetings, message colleagues, sign files".
- Chat with AI: dialog; "define conversations to remember"; skills for multi-step processes; "works locally on your server".
- Work with text (summarize, reword, change tone, proofread, headlines), Context Chat (answers about your files, scope limited to a folder or file), images (OCR, questions), audio (speech to text), image generation, document generation (documents, spreadsheets, presentations, PDFs), file context-menu actions, Context Agent using Unified Search.
- "Open source and self-hosted: several local large language models are supported."
GitHub README (nextcloud/assistant): the app adds a UI for the text processing feature; the available task types depend on provider apps installed (for example Local Large language model and the OpenAI/LocalAI integration). The admin manual lists local apps for llm2, Whisper speech-to-text, image generation, OCR and others, so a local model setup needs those apps and suitable hardware.
Gmail, Google Calendar and Outlook are not named on the Assistant page; the named calendar and chat targets are Nextcloud Calendar and Nextcloud Talk. Nextcloud's nav lists "Microsoft integrations: Outlook, Sharepoint, Teams and more" as a separate product area (not read in detail).

## Licence
- Assistant app: SPDX header "AGPL-3.0-or-later" in nextcloud/assistant README.
- Nextcloud server: GNU Affero General Public License v3 (COPYING file).

## Pricing
- nextcloud.com/assistant: no price, "Get a quote".
- nextcloud.com/pricing (read 2026-12-19): Nextcloud Enterprise Standard starting at 100 users for 71.29 EUR/user/year; Premium 104.99 EUR/user/year; Ultimate 204.75 EUR/user/year. The page does not state whether the Assistant is included in each plan.
- Cost of a self-hosted community install: not stated as a price on pages read; the licence is AGPL.

## Platforms
Nextcloud server for self-hosting; desktop clients for Windows, macOS, Linux and mobile apps for Android and iOS (nextcloud.com navigation "Windows, macOS, Linux, Android, iOS").

## Rechecked 2026-12-25
Status: Live. Rival prices were quoted, and Mail reply suggestions, task tools and MCP support were missing.

- Recurring prompts such as a morning briefing. "You can also schedule tasks in advance and set up recurring prompts like a morning briefing." (https://nextcloud.com/assistant/)
- Memories and skills. "Memories and skills" (https://nextcloud.com/assistant/)
- Reply suggestions in Mail. "reply suggestions in Nextcloud Mail" (https://nextcloud.com/assistant/)
- Agent can send email. "sending an email" (https://github.com/nextcloud/context_agent)
- Task tools. "Mark the grocery shopping task as completed." (https://docs.nextcloud.com/server/latest/admin_manual/ai/app_context_agent.html)
- Custom MCP tools. "Custom Tools using MCP" (https://docs.nextcloud.com/server/latest/admin_manual/ai/app_context_agent.html)
- Plans are Standard, Premium, Ultimate from 100 users. "Pricing starts at 100 users." (https://nextcloud.com/pricing/)
- AGPL. "The AGPL license provides legal certainty for all customers and users." (https://nextcloud.com/pricing/)
