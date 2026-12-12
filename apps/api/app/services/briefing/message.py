"""The brief's text on each surface: the message the model wrote, framed per channel.

The message is the one canonical text, its links markdown on a phrase. Every surface titles
the brief by its kind and day ("Your daily brief · Mon, Nov 30"): the push and in-app
notification carry the headline then the message under it, chat posts the edition image
captioned with the title and headline, then the message ending on the full-brief link, and
the email carries the message as it is.
"""

from datetime import date, datetime, timedelta
import re

from app.config.settings import settings
from app.constants.briefing import (
    BRIEF_EMAIL_SUBJECT,
    BRIEF_EMAIL_SUBJECT_LABELS,
    BRIEF_GREETINGS,
    BRIEF_TITLES,
    POSTMARKS_PATH,
    WEEKLY_DIGEST_SPAN_DAYS,
    BriefingKind,
)
from app.models.brief_payload_models import BriefingPayload
from app.services.briefing.formats import day
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER

# A linked phrase in the message, as markdown: every bot renders it natively, the
# email turns it into an anchor and the app into a link.
MESSAGE_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def brief_path(briefing_id: str) -> str:
    """Return the app path of one brief's standalone page."""
    return f"/brief/{briefing_id}"


def full_brief_url(briefing_id: str) -> str:
    """Return the brief's in-app page URL, its link when it has no heygaia.link."""
    return f"{settings.FRONTEND_URL}{brief_path(briefing_id)}"


def brief_message(payload: BriefingPayload) -> str:
    """Return the written message; a brief without one never passed generation, so it raises."""
    if not payload.message:
        raise ValueError(f"the {payload.date} brief has no message to deliver")
    return payload.message


def greeting(payload: BriefingPayload) -> str | None:
    """Greet the reader by first name for the hour the brief was written; None on a legacy row without one."""
    if payload.generated_at is None:
        return None
    hour = datetime.strptime(payload.generated_at, "%I:%M %p").hour  # noqa: DTZ007 -- a wall-clock reading, no instant
    words = next(said for start, said in reversed(BRIEF_GREETINGS) if hour >= start)
    first = (payload.recipient_name or "").partition(" ")[0]
    return f"{words}, {first}." if first else f"{words}."


def delivered_message(payload: BriefingPayload) -> str:
    """Return the message as every channel delivers it: a greeting, GAIA's text, then any new-stamp line."""
    parts = [greeting(payload), brief_message(payload)]
    stamp = payload.new_stamp
    if stamp is not None:
        parts.append(
            f"New stamp: {stamp.city}, {stamp.country}. {stamp.collected} of {stamp.total} "
            f"collected. [See your stamps]({settings.FRONTEND_URL}{POSTMARKS_PATH})"
        )
    return "\n\n".join(part for part in parts if part)


def _week_span(last: date) -> str:
    """Say the week ending on last: "Nov 23-29", or "Nov 30-Dec 6" across a month."""
    first = last - timedelta(days=WEEKLY_DIGEST_SPAN_DAYS - 1)
    end = f"{last.day}" if first.month == last.month else last.strftime("%b %-d")
    return f"{first.strftime('%b %-d')}-{end}"


def brief_title(kind: BriefingKind, payload: BriefingPayload) -> str:
    """Return what the brief is and when: "Your daily brief · Mon, Nov 30"."""
    on = payload.date
    when = on.strftime("%a, %b %-d") if kind is BriefingKind.DAILY else _week_span(on)
    return BRIEF_TITLES[kind].format(when=when)


def notification_body(payload: BriefingPayload) -> str:
    """Return the notification's text under its title: the headline, then the message."""
    return f"{payload.headline}\n\n{delivered_message(payload)}"


def chat_text(kind: BriefingKind, payload: BriefingPayload, link: str | None) -> str:
    """Return the chat post: the title and headline (the image's caption), then the message and link."""
    lead = f"{brief_title(kind, payload)}\n{payload.headline}"
    tail = f"\n\nFull brief: {link}" if link is not None else ""
    return f"{lead}{NEW_MESSAGE_BREAKER}{delivered_message(payload)}{tail}"


def email_subject(kind: BriefingKind, payload: BriefingPayload) -> str:
    """Return the brief's email subject: its kind and day, then its headline."""
    return BRIEF_EMAIL_SUBJECT.format(
        label=BRIEF_EMAIL_SUBJECT_LABELS[kind],
        day=day(payload.date),
        headline=payload.headline,
    )


def preheader(payload: BriefingPayload) -> str:
    """Return the inbox preview line under the subject: the message on one line, phrases unlinked."""
    text = MESSAGE_LINK_RE.sub(r"\1", delivered_message(payload))
    return " ".join(line.strip() for line in text.splitlines() if line.strip())
