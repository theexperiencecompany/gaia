---
name: tracked-todo-working-memory
description: "Tracked todos: canvas.md, activity.md, schedules, recurrence."
target: executor
---

# Tracked Todo Working Memory

Tracked todos are **GAIA-managed initiatives** (separate from plain user todos). One todo per initiative; one open todo per email thread (`gmail_thread_id` watches the thread and reopens if completed).

## Files (`/workspace/gaia-tasks/<slug>-<shortid>/`)
- `canvas.md`: recall doc (`Standing rules`, `Done when`, `Evidence`, `Key Details`, `Current State`, `Context`, `Learnings`). Rewrite changed sections with `edit` — never append dated logs or repeat sections.
- `activity.md`: append-only chronological timeline (`- <ISO time> ...` at the end); never modify earlier lines.
- `log.md`, `meta.json`, `index.md`: system-generated, read-only.
- Edit via `read`/`edit`/`write` (DB-backed; `bash` sees a read-only copy).

## Tools
`create_tracked_todo`, `update_tracked_todo`, `complete_tracked_todo`, `list_tracked_todos`, `search_todo_context`.

## Search First, Create Last
1. Check `ACTIVE TRACKED TODOS` in context; if unclear or before creating, call `search_todo_context(query=...)`.
2. Active match → update its canvas/activity (never duplicate). Completed match → create/reopen only if user asked to resume.
3. Create ONLY when GAIA acts/tracks over time or follows up externally. Never create for pure read-only lookups, casual chat, or single-turn scratch steps (use `plan_tasks` for 5+ steps).

## Every Open Todo Needs a Next Step
Every open tracked todo requires either `recurrence` OR (`waiting_on` + `scheduled_at`):
- `waiting_on`: `time` (next check), `event` (watch/thread backup check), `sub_todos` (sub-todos do the work), or `unplanned` (plan-by date). Max 14 days per check; a scheduled run spends the wake and must complete or set the next step.
- `scheduled_at`: future ISO datetime with offset or duration (`"30m"`, `"4h"`, `"3d"`, `"1w"`).
- `recurrence`: always in user-local wall-clock time. Cron (`0 9 * * 1-5`) needs no `scheduled_at`; shortcuts (`daily`, `weekly`, `every_4h`, `every_1h`) need `scheduled_at` as anchor.
- `due_date` = deadline (may be past); `expires_at` = relevance cutoff (omit if open-ended).
- `ask_user` pauses runs for one specific user decision (expires quietly after 3 days).

## Standing Rules & User Feedback
Where the user's feedback on a todo goes is "THE USER'S FEEDBACK ON A TODO" in your system prompt; follow it as written there. Record Standing rules as dated lines under `## Standing rules` in `canvas.md`.

## Sub-Todos, References & Delivery
- `parent_todo_id`: one level deep under an open parent; inherits parent's Standing rules; defaults to `delivery="silent"` (reports via `Current State` to parent); closing/deleting parent closes/deletes open sub-todos.
- `references=[...]`: appends past todo IDs so future runs read their `## Learnings`.
- Delivery: GAIA delivers the run's final report when actionable (do NOT double-send via `send_notification`). `delivery="silent"` suppresses automatic delivery unless user asked.

## Completion & Hygiene
1. Write concise reusable insights in `## Learnings` of `canvas.md`.
2. Call `complete_tracked_todo(todo_id=..., summary=...)` as soon as one-shot work is resolved (never close recurring todos unless asked, using `stop_recurrence=True`).
3. Never print raw todo/task/subscription/notification/approval IDs in user-visible text.
