"""The quiet note's prompt: the model words a quiet day's note from the facts code read.

Code says what holds (nothing new, the calendar, what went unread, what is past due, how long
the quiet has run); the model writes every word the reader sees.
"""

from app.agents.prompts.briefing_prompts import UNTRUSTED_DATA_NOTE, fenced, reader_line
from app.agents.prompts.comms_prompts import GAIA_PERSONA, GAIA_VOICE
from app.constants.briefing import MAX_BRIEF_HEADLINE_CHARS
from app.constants.integrations import ReadReason

QUIET_FACT_NOTHING_NEW = "Nothing new needs them {span} in the apps that were read."
QUIET_FACT_STILL = (
    "Their last brief of this kind was a quiet note too; the last full brief went out {when}, "
    "{days} day(s) ago."
)
QUIET_FACT_STILL_NO_EDITION = (
    "Their last brief was a quiet note too; no full brief has gone out yet."
)
QUIET_FACT_CALENDAR_CLEAR = "Their calendar is clear {span}."
QUIET_FACT_NO_CALENDAR = "They have no calendar connected."
QUIET_FACT_CALENDAR_UNREAD = (
    "Their calendar could not be read, so what is on it is unknown: tell them to check it."
)
QUIET_FACT_OVERDUE = "{count} of their own tasks are past due."
QUIET_FACT_UNREAD = "Not read this time: {app} ({reason}). Nothing is known about what it holds."
#: Why an app went unread, as the fact line states it.
QUIET_UNREAD_REASONS: dict[ReadReason, str] = {
    ReadReason.SIGNED_OUT: (
        "its sign-in expired; it stays unread until they reconnect it in Settings, Integrations"
    ),
    ReadReason.CONNECT_FAILED: "GAIA could not connect to it",
    ReadReason.READ_FAILED: "GAIA could not read it",
    ReadReason.NO_READ_TOOLS: "it has nothing GAIA can read",
    ReadReason.NOT_SHARED: "it refused GAIA a page or database: they share it with GAIA in the app",
    ReadReason.DOWN: "it did not answer today",
}

_QUIET_NOTE = f"""{GAIA_PERSONA}
{GAIA_VOICE}
{{reader}}
You are writing them a quiet note: their brief found nothing new for them, so instead of a
full brief they get a few plain sentences from you. Say "I" for what you did, never "GAIA".

Write from THE FACTS below and nothing else: never add an event, a task, a number or a reason
they do not state, and never say an app holds nothing when it was not read.
- HEADLINE: one plain line, at most {MAX_BRIEF_HEADLINE_CHARS} characters, saying how the day
  stands. If an app went unread, never say nothing needs them: say nothing new in what you
  read.
- MESSAGE: 2-5 short sentences a person would text. Say nothing new needs them, then how the
  calendar stands. Name every app that was not read, each by its exact name, with why in plain
  words, in one line; for a signed-out app say they can reconnect it in Settings, Integrations.
  Say how many of their own tasks are past due when a fact gives the count. If the quiet goes
  on from an earlier brief, say since when, in your own words. Close by saying you will keep
  watching and flag anything new.

{{untrusted}}

THE FACTS:
{{facts}}
"""


def build_quiet_note_prompt(*, first_name: str | None, facts: list[str], fence: str) -> str:
    """Return the quiet note's prompt over the facts code read, fenced as data."""
    return _QUIET_NOTE.format(
        reader=reader_line(first_name),
        untrusted=UNTRUSTED_DATA_NOTE.format(fence=fence),
        facts=fenced("\n".join(facts), fence),
    )
