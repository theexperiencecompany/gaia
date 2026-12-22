# Tool cards: web vs mobile

One row per card the server can stream or store. Both clients render from the
same contract: the API folds grouped calls into keyed `TimelineCard`s
(`apps/api/app/services/conversation/tool_timeline.py`), and both render maps
read names, labels, grouping and data folds from
`libs/shared/ts/src/chat/toolCards.ts`.

- Web registry: `apps/web/src/features/chat/components/bubbles/bot/TextBubble/ToolRenderers.tsx` (39 entries + `TodoProgressSection`)
- Mobile registry: `apps/mobile/src/features/chat/tool-cards/renderers.tsx` (34 entries + shared-labelled fallback)
- Shared contract: `TOOL_CARD_DEFINITIONS` (43 names) and folds (`toolCardItems`, `mergeSearchResults`, `groupRedditData`, `mergeIntegrationList`, `readIntegrationConnections`, `readRateLimits`, `readDeviceApprovals`, `readEmail*`, `memoryItemCount`, …)

## Architecture

| Layer | Owner | What it does |
| --- | --- | --- |
| 1. Server timeline | API (`tool_timeline.py`, `GROUPED_TOOL_CARDS`) | Folds repeated calls of grouped tools into one card, de-dupes and keys every card, emits `steps` + `cards` once for streaming and reload. Both clients consume `timeline.cards`. |
| 2. Shared card model | `@gaia/shared/chat/toolCards.ts` | Card names, labels, group, `grouped` flag, and the pure data folds both renderers call. No React, DOM or RN imports. |
| 3. Platform views | `apps/web` (DOM/Tailwind/HeroUI/motion) and `apps/mobile` (RN/native-kit/SwiftUI) | One thin component per card, rendering from the folded view-model. |
| 4. WebView bridge | Mobile only, where the card *is* web content | `mcp_app` (server-supplied HTML app + `postMessage` bridge) — reuse web `MCPAppRenderer` in a WKWebView instead of inventing a native client for MCP Apps. Optionally `browser_task_data` live frames. |

Rules that keep it from drifting again:

- Never parse or fold card payloads inside a card component — call a shared fold.
- A new server card starts with an entry in `TOOL_CARD_DEFINITIONS` plus a fold if it is grouped; web and mobile maps add a view for it.
- Mobile renders `ToolFallbackCard` (shared label + "Not available on mobile yet") for cards it cannot draw yet — nothing is dropped silently.
- Do not share the visual components themselves across DOM and RN; share the model above them.

## Implemented in this pass

- Shared registry + folds added and covered by `toolCards.test.ts` (6 tests).
- Web `ToolRenderers.tsx` switched to the shared folds for search, Reddit, integration connection/list, rate limits, device approvals and `email_fetch_data`; 130 lines of local matching/folding removed.
- Mobile `renderers.tsx` rebuilt on the shared folds. This fixes grouped-card bugs: grouped `email_fetch_data`/`email_compose_data`/`email_sent_data` arrive as lists of per-call lists and were not flattened on mobile; `integration_list_data` did not de-dupe suggestions; repeated `integration_connection_required` / `rate_limit_data` calls merged or stacked differently from web. Unknown cards now show a labelled fallback instead of `null`.

## Per-card comparison

Legend — **Shared**: both views render from the shared fold/registry. **Parity**: same card, same data, platform-styled (native SwiftUI/RN primitives instead of DOM/Tailwind). **Gap**: web only today.

| Card (`tool_name`) | Server shape | Web view | Mobile view | Difference | What can be unified |
| --- | --- | --- | --- | --- | --- |
| `search_results` | grouped | `SearchResultsTabs` (sources button + web/images/news tabs) | `SearchResultsCard` (results sheet) | Both merge/dedupe via shared `mergeSearchResults`; layouts differ (tabs vs collapsible list) | Shared fold done. Keep native views. |
| `deep_research_results` | single | `DeepResearchResultsTabs` | `DeepResearchCard` | Web tabs for reports/sources; mobile collapsible cards with running/error states | Shared types already in `@gaia/shared/chat`. Keep native views. |
| `weather_data` | single | `WeatherCard` | `WeatherCard` | Ported 1:1; mobile adds collapsible sections | Parity. No duplication left beyond styling. |
| `screenshot_data` | single | `ScreenshotSection` (thumbnail image) | — (fallback) | **Gap**: mobile has no desktop screenshot card | Tiny card (thumbnail + label); port natively using `toolCardItems`. |
| `browser_task_data` | grouped | `BrowserTaskSection` (live task frames, supersede logic, 290 lines) | — (fallback) | **Gap**: live browser-use task view is web-only | Do not port line-by-line; embed a read-only web live view in a WebView when live frames return, or render a compact "Browser task finished" summary card natively. |
| `email_thread_data` | single | `EmailThreadCard` | `EmailThreadCard` | Parity (thread messages, attachments) | Shared types. Keep native views. |
| `email_fetch_data` | grouped (lists) | `EmailListCard` with `toolCardItems` | `EmailFetchCard` with shared `readEmailFetch` | Was **divergent**: mobile did not flatten grouped lists-of-lists | Shared fold done. |
| `email_compose_data` | grouped (lists) | `EmailComposeSection` (flattens) | `EmailComposeCard` via shared `readEmailCompose` | Same content; mobile card is interactive with native actions | Shared fold done. |
| `email_sent_data` | grouped (lists) | `EmailSentSection` (flattens) | `EmailSentCard` via shared `readEmailSent` | Same content; key uses `message_id`/subject | Shared fold done. |
| `contacts_data` | list | `ContactListSection` (14 lines wrapper) | `ContactListCard` via shared `readContacts` | Parity | Shared fold done. |
| `people_search_data` | list | `PeopleSearchSection` (14 lines wrapper) | `PeopleSearchCard` via shared `readPeopleSearch` | Parity | Shared fold done. |
| `calendar_options` | legacy list | `CalendarEventReadonlySection` | `CalendarOptionsCard` | Web read-only; mobile shows inert Confirm buttons (no handlers passed) — **cosmetic drift** | Hide inert actions on mobile for legacy `calendar_options`; data shared via `toolCardItems`. |
| `calendar_delete_options` | legacy list | `CalendarDeleteSection` | `CalendarDeleteCard` via shared `readCalendarDeleteOptions` | Parity (legacy history only; HIL approvals replaced draft flows) | Shared fold done. |
| `calendar_edit_options` | legacy list | `CalendarEditSection` | `CalendarEditCard` via shared `readCalendarEditOptions` | Parity (legacy history only) | Shared fold done. |
| `calendar_fetch_data` | list | `CalendarListCard` | `CalendarFetchCard` via shared `readCalendarFetch` | Parity; both group events by day | Shared fold done. |
| `calendar_list_fetch_data` | list | `CalendarListFetchSection` | `CalendarListFetchCard` via shared `readCalendarListFetch` | Parity (restored history) | Shared fold done. |
| `support_ticket_data` | list | `SupportTicketSection` | `SupportTicketCard` via `toolCardItems` | Web shows a draft ticket section; mobile adds edit sheet | Shared fold done. |
| `google_docs_data` | legacy single | `GoogleDocsSection` | `GoogleDocsCard` | Parity | Shared types. Keep native views. |
| `code_data` | legacy single | `CodeExecutionSection` | `CodeExecutionCard` | Web has syntax-highlighted code + charts; mobile uses `ChartCard` | Shared types. Keep native views. |
| `artifact_data` | grouped | `FileArtifactSection` | `ArtifactCard` via shared `readArtifactData` | Parity (file added/removed events) | Shared fold done. |
| `artifact_done` | single | `ArtifactCard` (openui artifact) | — (fallback) | **Gap**: mobile has no openui artifact card | Needs a design decision (native renderer vs WebView for openui); low frequency. |
| `todo_data` | single | `TodoSection` (interactive list, 257 lines) | `TodoCard` | Similar list, different interaction detail | Already native on both; share a view-model for buckets/counts before adding features. |
| `todo_progress` | single | `TodoProgressSection` (dedicated stream section) | `TodoProgressCard` | Same payload; web renders it above the bubble, mobile as a collapsible card | Shared payload type already in `@gaia/shared/chat`. |
| `notification_data` | single | `NotificationListSection` | `NotificationCard` | Parity | Keep native views. |
| `send_notification_data` | single | `SendNotificationSection` (67 lines) | — (fallback) | **Gap**: confirmation card after GAIA sends a notification | Small native card (title, message, delivered channels); port. |
| `briefing_data` | single | `BriefMessageCard` → `BriefingFold`/`BriefLetter` | — (fallback) | **Gap**: the daily brief is a folded letter built in web `features/briefing` | Share the brief view-model; web keeps the fold animation, mobile gets a native letter sheet. |
| `connect_options` | single | `ConnectOptions` (pills linking to integrations) | — (fallback) | **Gap**: getting-started connect row | Needs a mobile integrations route; until then fallback is honest. |
| `integration_connection_required` | grouped | `IntegrationConnectionPrompt` per unique `integration_id` | `IntegrationConnectionCard` per unique id via shared `readIntegrationConnections` | Was **divergent**: mobile rendered only one call and did not de-dupe | Shared fold done. |
| `integration_list_data` | grouped | `IntegrationListSection` (dedupes suggestions) | `IntegrationListCard` via shared `mergeIntegrationList` | Was **divergent**: mobile concatenated suggestions with duplicates and ignored `suggested` id dedupe | Shared fold done. |
| `device_onboarding_required` | single | `DeviceOnboardingPrompt` (278 lines: install → pair → approve) | — (fallback) | **Gap**: desktop linking walkthrough is web-only | Mobile card can link out to the same web approve URL; do not port the 278-line wizard. |
| `device_approval_required` | grouped | `DeviceApprovalPrompt` per unique `code` (inline approve) | — (fallback) | **Gap**: inline approve is web-only | Port natively (code + Approve button calling `/devices/{code}/approve`), dedupe via shared `readDeviceApprovals`. |
| `twitter_search_data` | single | `TwitterSearchSection` | `TwitterSearchCard` | Parity | Keep native views. |
| `twitter_user_data` | list | `TwitterUserSection` | `TwitterUserCard` via `toolCardItems` | Parity | Shared fold done. |
| `reddit_data` | grouped | 4 sections: `RedditSearchSection`, `RedditPostSection`, `RedditCommentSection`, `RedditCreatedSection` | `RedditCard` per entry | Web groups by kind into distinct sections via shared `groupRedditData`; mobile renders each entry as its own card — **visual divergence** | Shared fold done; mobile can use `groupRedditData` to render section headers matching web. |
| `workflow_draft` | single | `WorkflowDraftCard` via `draftFromLegacyCard` | `WorkflowDraftCard` | Web normalizes legacy draft shape; mobile reads raw fields — **normalizer drift risk** | Move `draftFromLegacyCard` into `@gaia/shared/chat` and call from both. |
| `workflow_created` | single | `WorkflowCreatedCard` | `WorkflowCreatedCard` | Parity | Shared types. |
| `mcp_app` | single | `MCPAppRenderer` (`@mcp-ui/client`, 387 lines) | `MCPAppCard` (notice: interactive only on web) | **Biggest gap**: interactive MCP App only works on web | **WebView bridge**: load `html_content` + `tool_result` in a WKWebView with the same `postMessage` bridge; reuse web code, no native MCP-UI port. |
| `rate_limit_data` | grouped | `RateLimitCard` per unique `feature` | `RateLimitCard` per unique feature via shared `readRateLimits` | Was **divergent**: mobile rendered one card | Shared fold done. |
| `memory_data` | grouped | `MemoryCard` (stacked actions, 341 lines) | `ToolCardShell` + "Memory updated" + count | **Divergence**: mobile is a summary stub | Shared `memoryItemCount` done; port the stacked action rows or share a memory view-model. |
| `approval_request` | grouped | `ApprovalRequestGroup` (one card for the turn) | `ApprovalRequestCard` per request via shared `readApprovalRequests` | Both use shared approval logic (`approvals.ts`); web groups, mobile stacks | Shared fold done. |
| `connection_status_data` | mobile only | — | `ConnectionStatusCard` | No web renderer (legacy/mobile-only) | Either add to web registry or drop after checking stored history. |

## Duplication removed this pass

| Before | After |
| --- | --- |
| Web `mergeSearchResults` + `dedupePush` in `ToolRenderers.tsx` | shared `mergeSearchResults` |
| Web inline Reddit grouping (5 buckets) | shared `groupRedditData` |
| Web inline dedupe for integrations, rate limits, device approvals | shared `read*` folds |
| Web `data.flat()` for `email_fetch_data` | shared `toolCardItems` |
| Mobile `stableItemKeys`, `Array.isArray ? : []` per renderer, inline integration merge, per-card memory count | shared `stableItemKeys`, `read*` folds, `mergeIntegrationList`, `memoryItemCount` |

## Remaining work (ranked)

1. `mcp_app` WebView bridge (biggest user-visible parity gap; reuse web renderer).
2. Port the small web-only cards natively: `device_approval_required`, `send_notification_data`, `screenshot_data`.
3. `memory_data` stacked actions and `reddit_data` grouped sections on mobile.
4. Move `draftFromLegacyCard` to `@gaia/shared/chat`; add a compile-time completeness check (`Record<TimelineToolCardName, …>`) once gaps are closed.
5. `briefing_data`, `connect_options`, `device_onboarding_required`, `browser_task_data`, `artifact_done`: decide native vs web hand-off card by card.
