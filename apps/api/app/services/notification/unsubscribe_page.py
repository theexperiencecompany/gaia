"""The page an unsubscribe link opens: it asks first, because mail scanners open links too."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from app.config.settings import settings
from app.constants.email import EmailTopic
from app.services.email.service import jinja_env

_TEMPLATE: Final = "unsubscribe_page.html"
_SETTINGS_PATH: Final = "/settings/notifications"
_LOGO_PATH: Final = "/images/logos/logo.webp"
_STILL_SENT: Final = "I'll still send receipts, support replies and anything your account needs."
_THE_REST: Final = "Everything else stays on."


class Stop(StrEnum):
    """Which button was pressed; a mail app's one-click names neither and means TOPIC."""

    TOPIC = "topic"
    ALL = "all"


@dataclass(frozen=True, slots=True)
class _Button:
    label: str
    stop: Stop


@dataclass(frozen=True, slots=True)
class _Words:
    question: str
    done: str
    text: str
    button: str
    #: Said instead of text once it stopped.
    after: str | None = None


_ALL_BUTTON = _Button("Stop all email", Stop.ALL)
_WORDS: Final[dict[EmailTopic | None, _Words]] = {
    EmailTopic.BRIEFS: _Words(
        question="Stop getting briefs by email?",
        done="Done. No more brief emails.",
        text="They'll still be waiting for you in GAIA.",
        button="Stop brief emails",
    ),
    EmailTopic.UPDATES: _Words(
        question="Stop getting results and reminders by email?",
        done="Done. No more results or reminders by email.",
        text="They'll still be waiting for you in GAIA.",
        button="Stop these emails",
    ),
    EmailTopic.TIPS: _Words(
        question="Stop getting tips and check-ins?",
        done="Done. No more tips or check-ins.",
        text="That's ideas for what to hand me, badges, and a nudge when you've been away.",
        button="Stop tips and check-ins",
        after=_THE_REST,
    ),
    EmailTopic.NEWS: _Words(
        question="Stop getting news and offers?",
        done="Done. No more news or offers.",
        text="That's what's new in GAIA, and a deal now and then.",
        button="Stop news and offers",
        after=_THE_REST,
    ),
    None: _Words(
        question="Stop all email from GAIA?",
        done="Done. No more email from GAIA.",
        text=_STILL_SENT,
        button=_ALL_BUTTON.label,
    ),
}


def ask_page(token: str, topic: EmailTopic | None) -> str:
    """Ask whether to stop the link's topic, or everything."""
    words = _WORDS[topic]
    first = _Button(words.button, Stop.TOPIC if topic else Stop.ALL)
    return _page(
        title=words.question,
        text=words.text,
        token=token,
        buttons=[first, _ALL_BUTTON] if topic else [first],
    )


def done_page(token: str, stopped: EmailTopic | None) -> str:
    """Say what stopped, offer to stop the rest, and say where to turn it back on."""
    words = _WORDS[stopped]
    return _page(
        title=words.done,
        text=words.after or words.text,
        token=token,
        buttons=[_ALL_BUTTON] if stopped else [],
        settings_label="Changed your mind? Turn it back on in Settings",
    )


def invalid_page() -> str:
    """Say the link is broken, and where the same choice lives."""
    return _page(
        title="This link doesn't work",
        text="It may have been cut short. You can also choose what I email you in Settings.",
        settings_label="Open Settings",
    )


def _page(
    *,
    title: str,
    text: str,
    token: str | None = None,
    buttons: Sequence[_Button] = (),
    settings_label: str | None = None,
) -> str:
    return jinja_env.get_template(_TEMPLATE).render(
        title=title,
        text=text,
        action=f"?token={token}",
        buttons=buttons,
        asking=settings_label is None,
        settings_label=settings_label,
        settings_url=f"{settings.FRONTEND_URL}{_SETTINGS_PATH}",
        logo_url=f"{settings.FRONTEND_URL}{_LOGO_PATH}",
    )
