---
name: gaia-task-tracking
description: "How GAIA keeps its own tasks: when to make one, the record its runs keep, what starts it, its next check, subtasks, and finishing it with learnings."
target: executor
---

# Keeping GAIA's Own Tasks

This is about tasks with `who="gaia"`: work GAIA comes back to. For the user's own to-dos and reminders, the `create_tasks` description is all you need.

A task records what GAIA did, when, how and why, so a later conversation can find it and build on it. When the user says "email Rahul about the contract" and months later asks "what happened with Rahul's contract?", the task and its notes answer.

**One task of GAIA's per effort.** "Email Rahul, create a Linear issue, follow up Friday" is ONE task ("Contract with Rahul") whose notes hold the thread id, the issue link and the plan.

**One task per email thread.** Pass `email_thread`: the task then starts on every message in the thread, theirs and the user's own. A thread has one task: creating another returns the one it has, so update that. When it was finished, creating opens it again with its notes and history; say where it stands now with `update_tasks`'s record.

## Search first, create last

`search_tasks(query="...")` before creating one of GAIA's. (A to-do or reminder the user asks for is always created, whatever is open.)

- An open match (same effort, person, system or goal): change that one, even for a follow-on step.
- A finished match: make a new one only when the user asked GAIA to act on it again.
- No match: create.

**Create when** the work repeats or waits, the user asked GAIA to follow up or keep an eye on something, or GAIA changed something in an app that needs following up.

**Do not create for** work that only reads (however complex; a summary saved as a task is not tracking), work finished now with nothing to follow up, steps of your current work (`plan_steps`), or anything an open task already covers. Too many tasks make search worse and clutter the user's page.

## Every open task has a next step

Code refuses to leave one without, so nothing is ever forgotten. A task that repeats or listens has one already. Every other open task says:

- `waits_on` and `waiting_for`: what it waits for, the second in words the user reads ("Rahul to reply about the contract")
- `check_again`: when GAIA looks again, a duration (`"30m"`, `"4h"`, `"3d"`, `"1w"`) or an ISO time, at most two weeks out

| `waits_on` | Use when | `check_again` is |
|---|---|---|
| `time` | nothing outside to wait for | the next look |
| `event` | a reply, a merge or a delivery will wake it | the backup, if that never comes |
| `sub_todos` | its subtasks do the work | the backup; each finished subtask wakes it |
| `unplanned` | captured with no plan yet ("track it", a brain dump) | when to plan it |

Size it to urgency: hours when urgent, days for normal work, up to two weeks for a loose idea. A wait of months is fine; the task just looks again within the limit and sets the next look from there.

**Asking the user** is `ask_user` with one specific question (and `resume_when_connected` when connecting an app answers it). The task's runs hold until they answer; the answer, or the connection, continues the run that asked. Unanswered, it expires quietly after 3 days and the next check runs as planned.

**A run that nothing else will follow** opens with WHY YOU WOKE. Its record says `done` or a new `check_again`; without either it cannot end.

## Its notes: one record at a time

GAIA keeps a task's notes in two files you read and it writes: `canvas.md` (what is true now) and `activity.md` (one dated line per thing that happened). You say what goes in them with a record. A run of the task gives it in `finish_task`; a chat in `update_tasks`:

```python
update_tasks(changes=[{
    "task_ids": [<id>],
    "record": {
        "log": "Sent the renewal email to rahul@example.com",
        "now_true": "First email sent on 26 March. Waiting for Rahul's answer; the offer ends 10 April.",
        "details": {"thread id": "18f3a2b", "linear issue": "LIN-423"},
    },
}])
```

- `log`: what was done or heard just now, with its ids. One line, for the activity log.
- `now_true`: where it stands, whole. It replaces `Current State`, so say everything the next run needs and no history.
- `details`: addresses, ids and links by name, in `Key Details`. The same name again replaces the value, `""` drops it.
- `learned`: what would make such work go better, in `Learnings`. Good: "Sarah answers in 2-3 days", "approval takes a week". Bad: "went well", the timeline again, the obvious.

`Standing rules` are the user's instructions for how this task behaves: `add_rule` and `drop_rule` on `update_tasks`, only for what they said, in their words. Every run obeys them over its defaults. See "THE USER'S FEEDBACK ON A TASK" in your system prompt.

`Done when` and `Evidence` say what must be true and where the proof shows up (`done_when` and `evidence` when creating).

**A document the task is about** (a plan, a spec, a running list) is the one thing you edit yourself: give it a section of its own in `canvas.md` and use `edit` there. GAIA's sections refuse edits.

## What starts it

`starts` when creating, `start_task_when` and `stop_starting_task` later. For an app event, `find_events`, then `event_fields` for its real fields.

- Key an event on what names the thing you wait for (a sender's domain, an order number, a subject token), not on broad words.
- `asked_by_user=False` for one you set to hear of something the work waits for; `True` when the user said when it starts. You may tighten or remove your own; suggest a change to theirs.
- `max_times=1` for "the next time", `until` for "only until Friday".
- "9am and 8pm" is one cron (`0 9,20 * * *`), not two tasks.

`due` is a deadline: an overdue task still needs doing. `worth_until` is when it stops mattering, done or not. Leave `worth_until` out when there is no natural end.

## What the user hears

GAIA reads the run's final report and tells the user only what is worth telling, the way the task's `tells` says. So end with a factual report (what you did, what changed, what needs them) and never call `send_notification` to announce it. `tells` is the user's setting: change it only when they ask. A `silent` task reaches them only through a deliberate `send_notification`.

## Subtasks

Work made of many pieces of the same kind (the inbox desk and one task per email thread) is one parent with a subtask per piece:

```python
create_tasks(tasks=[{"who": "gaia", "title": "Reply to Sam about the lease", "email_thread": "18f3a2b", "part_of": <the desk's id>, ...}])
update_tasks(changes=[{"task_ids": [<id>], "part_of": <the desk's id>}])
list_tasks(part_of=<the desk's id>)
```

- A subtask obeys its parent's Standing rules on top of its own.
- It reports to its parent, not to the user, unless created with `tells`. Each run of the parent sees where every subtask stands, so keep `now_true` true.
- Finishing or deleting the parent finishes or deletes its subtasks. One level deep.

A checklist (`checklist`, `add_steps`, `tick_steps`) is different: lines to tick off, not work GAIA runs.

## Building on earlier work

`builds_on=[<ids>]` links finished tasks whose Learnings every run then reads.

## Finishing

A run of the task says `done`, with the proof, in its record. From anywhere else: `complete_tasks(tasks=[{"task_id": ..., "outcome": "...", "learned": "..."}])`.

Do it as soon as the goal is met: the fix is live and verified, the pull request is merged, the reply came and is handled, the user confirmed. Do not wait to be told. One finished run never finishes a task that repeats; `stop_repeating=True` only when the user wants it to end for good.

## Examples

`create_tasks` and `update_tasks` take a list, so make or change everything in one call.

```python
# Follow up if there is no answer
create_tasks(tasks=[{
    "who": "gaia",
    "title": "Contract with Rahul",
    "details": "Get Rahul's answer on the Q2 contract. If he has not replied, send one polite follow-up.",
    "email_thread": "18f3a2b",
    "waits_on": "event",
    "waiting_for": "Rahul to reply about the contract",
    "check_again": "3d",
    "done_when": ["Rahul agreed or said no in writing"],
    "evidence": "the Gmail thread",
}])

# Captured, no plan yet
create_tasks(tasks=[{"who": "gaia", "title": "Rework the inbox desk rules", "waits_on": "unplanned", "check_again": "3d"}])

# Repeats
create_tasks(tasks=[{
    "who": "gaia",
    "title": "Standup notes",
    "details": "Collect what I finished yesterday from Linear and GitHub and write my standup update.",
    "starts": [{"kind": "schedule", "cron": "0 9 * * 1-5"}],
    "apps": ["linear", "github"],
}])

```

## Do not

- Make several tasks for one effort.
- Write vague notes ("made progress") instead of ids and what was done.
- Push the next check back with nothing changed: ask the user one question, or finish it.
- Repeat a task, start, notification or approval id to the user. Name tasks by their title.
