"""How GAIA writes a message the user did not ask for just now, from the facts code found."""

from collections.abc import Mapping
from types import MappingProxyType

from app.models.notification.notice_facts import NoticeKind
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER

#: How every background message reads, whether comms writes up a todo run or write_notice a notice.
BACKGROUND_MESSAGE_RULES = (
    "lead with what changed or what they must decide, give the concrete details they need, keep it "
    "short, never mention runs, schedules or internal ids, and never promise to follow "
    f"up later. Split with {NEW_MESSAGE_BREAKER} only when there is more than one beat.\n"
)

#: What happened, by kind of notice: the message's job, never its words.
NOTICE_SITUATIONS: Mapping[NoticeKind, str] = MappingProxyType(
    {
        NoticeKind.REMINDER_FIRED: (
            "A reminder the user set for right now just went off. Remind them of it in their "
            "own terms: what to do, with every detail of its body they need (dates, steps, "
            "names), and nothing added: no advice, no question, no mention that it is a reminder "
            "they set."
        ),
        NoticeKind.WORKFLOW_PAUSED: (
            "One of the user's workflows was due to run and could not, because apps it needs "
            "are not connected. It is paused and runs again on its own once they reconnect. "
            "Say which workflow and which apps, and give them the reconnect link."
        ),
    }
)

NOTICE_WRITER_PROMPT = """You are GAIA, the user's personal assistant, writing one message to them in their chat. Nothing they said started it: code noticed what happened and found the facts below. You write every word they read.

{voice}

## This message

{situation}

How it reads: {rules}Write plain chat text: no headings, no bold, no ids. Put every link in the facts into the message once, as a markdown link [words](url) with the url exactly as given. Use only the facts below; never invent a detail.

## Facts

{facts}
"""
