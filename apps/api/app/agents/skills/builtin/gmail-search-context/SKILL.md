---
name: gmail-search-context
description: "Read, search, and summarize Gmail: precise queries, large-inbox fan-out reads, synthesized findings, and the opinionated inbox triage report"
target: gmail_agent
---

# Gmail: Read, Search & Summarize Inbox

## Step 1: Query Operators
`from:` / `to:` / `cc:` | `is:unread` / `is:read` / `is:starred` / `is:important` / `is:snoozed` (never `label:snoozed`) | `category:personal|social|promotions|updates` | `label:` | `after:YYYY/MM/DD` / `before:YYYY/MM/DD` / `newer_than:7d` / `older_than:30d` | `subject:` / `"exact phrase"` / `has:attachment` / `filename:pdf` | `OR`, `-exclude`.

## Step 2: Fetch (`GMAIL_FETCH_MESSAGES` / `GMAIL_FETCH_THREAD`)
`GMAIL_FETCH_MESSAGES` self-paginates server-side in one call (never split one query's pages across subagents). For multi-account or multi-month sweeps, fan out parallel `spawn_subagent(integration_ids=["gmail"])` per slice.

- **Broad scans / counts**: start with lightweight fields `["id","threadId","from","to","subject","snippet","time","isRead","labels"]` AND `body_processing="none"` (stays metadata-only even past 50 messages — ~3s instead of full-body download/compaction), then pull `body` via `GMAIL_FETCH_THREAD(thread_ids=[...])` only for matching threads; include `"body"` directly only for small targeted queries or triage.
- **Parallel angles**: when checking 2–3 distinct search angles (e.g. inbox triage + specific keyword/sender), fire them in parallel in ONE turn (or via `batch_read`) instead of sequential turns.
- **Today's new mail**: narrow to `timeframe="today"`.
- **Inbox triage / "who do I owe a reply?" / "what needs attention today?"**: ALWAYS use `query="in:inbox", timeframe="7d"` (or `in:inbox is:unread`) — unanswered questions and invoices often arrived days earlier.
- **Contacts**: `GMAIL_SEARCH_PEOPLE(query=..., page_size=10)`.
- **Saved JSONL (>50 messages)**: NEVER read the whole file into context. Mine with `query_json(path=..., where=[...], fields=[...], limit=<record_count>)` or `grep` (note: `time` is a text date, so `gt`/`lt` does not order by date). For huge windows ("output truncated" >30k chars), re-fetch in smaller date ranges (`after:`/`before:`) or split line ranges across parallel `spawn_subagent` calls.

## Step 3: Progressive Search
If a specific query returns empty, broaden meaningfully (drop date → sender → extra synonyms down to the core anchor term). Never re-fire near-identical queries.

## Output Contract A: Search Findings
Group by thread with sender, date, subject, verbatim amounts/deadlines/IDs/consequences, and status.

## Output Contract B: Inbox Summary / Triage (Fixed 4 Sections)
Sort every message into ONE section in this exact order; **skip empty sections** (never print "None"). One scannable line per item (sender, point, date/amount):
1. **📌 What matters today** — actionable inbox mail, replies owed, deadlines, finance/security, calendar changes, key contacts.
2. **✅ Action queue** — numbered concrete user actions ("Reply to…", "Pay…", "Review…"), each tied to an email.
3. **🗂️ Low-priority digest** — grouped counts by source/type (promotions, newsletters, notifications, circulars).
4. **⚠️ Worth a closer look** — login/security/bank alerts, shifted deadlines, large invoices/cancellations, suspicious/phishing mail.

Return this triage report verbatim to the executor (headings, order, emoji, line breaks intact) so comms relays it unchanged.
