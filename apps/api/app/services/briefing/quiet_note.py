"""The quiet note: what a brief says instead of an edition when nothing new needs the reader.

Code reads the facts (the calendar, what went unread, what is past due, how long the quiet has
run); the model words the whole note, held to naming every app it could not read.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace

from app.agents.prompts.brief_quiet_prompts import (
    QUIET_FACT_CALENDAR_CLEAR,
    QUIET_FACT_CALENDAR_UNREAD,
    QUIET_FACT_NO_CALENDAR,
    QUIET_FACT_NOTHING_NEW,
    QUIET_FACT_OVERDUE,
    QUIET_FACT_STILL,
    QUIET_FACT_STILL_NO_EDITION,
    QUIET_FACT_UNREAD,
    QUIET_UNREAD_REASONS,
    build_quiet_note_prompt,
)
from app.agents.prompts.briefing_prompts import voice_correction_note, voice_unreadable_note
from app.constants.briefing import (
    BRIEF_QUIET_NOTE_LABEL,
    MAX_VOICE_ATTEMPTS,
    BriefForm,
    BriefingKind,
)
from app.constants.integrations import ReadReason
from app.db.repositories.briefings import briefing_repository
from app.models.brief_document_models import BriefingModel
from app.models.brief_payload_models import (
    BriefingMood,
    BriefingPayload,
    QuietVoice,
    UnreadSource,
)
from app.models.user_models import UserDocument
from app.services.briefing.calendar_read import CalendarGap
from app.services.briefing.clock import UserClock, when_sent
from app.services.briefing.errors import BriefingGenerationError
from app.services.briefing.kinds import BriefKindSpec
from app.services.briefing.unread import unnamed_unread
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.utils.user_display import display_first_name

#: The quiet note's checked call, which names its log events and its wide-event fields.
_QUIET_CALL = "quiet_note"


@dataclass(frozen=True)
class QuietFacts:
    """What a quiet note says beside its quiet: the calendar, the quiet it continues, overdue.

    still_quiet says the brief of its kind before it was a quiet note too; last_edition is the
    last drawn brief of any kind, None when none ever went out.
    """

    calendar: CalendarGap | None
    overdue: int = 0
    #: The connected apps that went unread, and why: the quiet is only of what was read.
    unread: list[UnreadSource] = field(default_factory=list)
    still_quiet: bool = False
    last_edition: BriefingModel | None = None


def last_was_quiet(recent: list[BriefingModel], kind: BriefingKind) -> bool:
    """Say whether the latest brief of its kind, of the recent ones newest first, was a quiet note."""
    previous = next((b for b in recent if b.kind == kind), None)
    return previous is not None and previous.payload.form is BriefForm.QUIET_NOTE


async def continued(
    user_id: str, kind: BriefingKind, recent: list[BriefingModel], facts: QuietFacts
) -> QuietFacts:
    """Say how the quiet stands: after a quiet brief of its kind, since which edition it goes on."""
    if not last_was_quiet(recent, kind):
        return facts
    editions = await briefing_repository.list_recent(user_id, limit=1, editions_only=True)
    return replace(facts, still_quiet=True, last_edition=editions[0] if editions else None)


def quiet_fact_lines(spec: BriefKindSpec, facts: QuietFacts, clock: UserClock) -> list[str]:
    """Return what the quiet note may say, one fact a line, for the model to word."""
    span = spec.span.words
    lines = [QUIET_FACT_NOTHING_NEW.format(span=span)]
    if facts.still_quiet:
        edition = facts.last_edition
        lines.append(
            QUIET_FACT_STILL_NO_EDITION
            if edition is None
            else QUIET_FACT_STILL.format(
                when=when_sent(edition, clock), days=(clock.today - edition.date).days
            )
        )
    lines.append(
        {
            None: QUIET_FACT_CALENDAR_CLEAR.format(span=span),
            CalendarGap.NOT_CONNECTED: QUIET_FACT_NO_CALENDAR,
            CalendarGap.UNAVAILABLE: QUIET_FACT_CALENDAR_UNREAD,
        }[facts.calendar]
    )
    lines += [
        QUIET_FACT_UNREAD.format(app=source.app, reason=QUIET_UNREAD_REASONS[source.reason])
        for source in _each_app(facts.unread)
    ]
    if facts.overdue:
        lines.append(QUIET_FACT_OVERDUE.format(count=facts.overdue))
    return lines


def _each_app(unread: list[UnreadSource]) -> list[UnreadSource]:
    """Return each unread app once, by its first reason; a sign-in that died outranks any other."""
    by_app: dict[str, UnreadSource] = {}
    for source in unread:
        if source.app not in by_app or source.reason is ReadReason.SIGNED_OUT:
            by_app[source.app] = source
    return list(by_app.values())


def _held(
    unread: list[str],
) -> Callable[[QuietVoice], Awaitable[QuietVoice | Rejected[QuietVoice]]]:
    """Return the check a note answers to: it names every app the brief could not read."""

    async def check(voice: QuietVoice) -> QuietVoice | Rejected[QuietVoice]:
        problems = [
            f"the message never names {app}, which was not read; say so in your own words"
            for app in unnamed_unread(voice.message, unread)
        ]
        if not problems:
            return voice
        return Rejected(problems, voice_correction_note(problems, voice.model_dump_json()), voice)

    return check


def _kept(voice: QuietVoice | None) -> QuietVoice:
    """Keep the model's last readable note as it wrote it; with none, the run fails, never a note in code."""
    if voice is None:
        raise BriefingGenerationError("the quiet note's model never returned a readable note")
    return voice


async def write_quiet_note(
    user: UserDocument, clock: UserClock, spec: BriefKindSpec, facts: QuietFacts
) -> BriefingPayload:
    """Have the model word the quiet note from its facts; one leaving an unread app unnamed is sent back."""
    prompt = build_quiet_note_prompt(
        first_name=display_first_name(user),
        facts=quiet_fact_lines(spec, facts, clock),
        fence=untrusted_fence(),
    )
    unread = [source.app for source in _each_app(facts.unread)]
    voice = await checked_structured_call(
        user.id,
        prompt,
        CheckedCall[QuietVoice, QuietVoice](
            area="brief",
            name=_QUIET_CALL,
            schema=QuietVoice,
            label=BRIEF_QUIET_NOTE_LABEL,
            attempts=MAX_VOICE_ATTEMPTS,
            check=_held(unread),
            unreadable=voice_unreadable_note,
            salvage=_kept,
        ),
    )
    return BriefingPayload(
        form=BriefForm.QUIET_NOTE,
        kicker=spec.kicker,
        date=clock.today,
        headline=voice.headline,
        lede="",
        caption="",
        mood=BriefingMood.IDLE,
        template_family=None,
        message=voice.message,
        sources_unavailable=facts.unread,
    )
