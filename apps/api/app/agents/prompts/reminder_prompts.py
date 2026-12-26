"""What a reminder is and is not, for the reminders manual topic and the notes its activation brings."""

from typing import Final

from app.constants.todos import PING_WITH_FOLLOW_THROUGH_RULE

REMINDER_RULES: Final[
    str
] = f"""A reminder is a scheduled ping to the USER: "remind me to call Sam at 3pm",
"ping me in 20 minutes", "every weekday at 9am tell me to stand up". It fires at
its time and notifies the user. It does NOT run the agent or perform any action,
it just nudges. That is the line between a reminder and the rest:

- **Reminder**: fires a notification to the user at a time. No agent work.
- **Workflow**: runs the full agent (with tools) on a schedule/event. Use it
  when the automation must DO something (fetch, summarize, post), not just nudge.
- **Tracked todo**: institutional memory of an initiative GAIA acts on. Can be
  scheduled, but it records work; it is not a bare nudge.

"Remind me", "ping me", "alert me", "set a timer", "notify me in N minutes" are
reminders. "Every morning summarize my email" is a workflow.
{PING_WITH_FOLLOW_THROUGH_RULE}

- **Timezone:** times are read in the user's home timezone unless they name
  another. Do not convert to UTC yourself.
- **Recurrence:** one-off ("at 3pm today") or recurring ("every weekday at 9am").
- **Deleting** a reminder is destructive and goes through the approval check.

Reminders show on the user's reminders view in the app and deliver through their
notification channels when they fire."""
