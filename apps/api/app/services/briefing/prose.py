"""Voice the brief, hold its slots to its facts, and build the payload from it.

Code builds every fact; the agent writes only the voice. Prose whose slots break a fact is sent
back with the problems named; when the last attempt still fails, the run fails and is tried
again (briefing.pipeline): code never writes a brief of its own (briefing.checked_call).
"""

from dataclasses import dataclass, field
import re

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.agents.prompts.briefing_prompts import (
    RecentLines,
    reader_line,
    voice_correction_note,
    voice_unreadable_note,
)
from app.constants.briefing import (
    BRIEF_VOICE_LABEL,
    FREQUENCY_CLAIMS,
    MAX_VOICE_ATTEMPTS,
    MESSAGE_LINE_MAX_SENTENCES,
)
from app.models.brief_document_models import BriefingModel
from app.models.brief_payload_models import BriefVoice
from app.models.brief_slot_models import LinkSlot
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.user_models import UserDocument
from app.services.briefing.checked_call import (
    CheckedCall,
    Rejected,
    checked_structured_call,
)
from app.services.briefing.claims import claim_problems
from app.services.briefing.clock import UserClock
from app.services.briefing.facts import Facts
from app.services.briefing.formats import opening_line
from app.services.briefing.slots import (
    SlotValues,
    referenced_facts,
    render_slots,
    slot_problems,
)
from app.services.briefing.unread import unnamed_unread
from app.services.links.service import attach_link
from app.services.links.urls import build_url
from app.utils.timezone import Timezone
from app.utils.user_display import display_first_name
from app.utils.user_preferences_utils import build_user_context_parts, onboarding_preferences


async def links_in(user_id: str, message: str, facts: Facts) -> dict[int, str]:
    """Return the address of each fact the message links, minting a deliverable's heygaia.link.

    Only a linked deliverable is minted, so a forwarded brief exposes exactly what it links;
    one whose sharing is off has no address, and its phrase stays text.
    """
    linked = referenced_facts(message)
    links = {i: url for i, url in facts.addresses.items() if i in linked}
    for fact_id, todo_id in facts.deliverables.items():
        if fact_id not in linked:
            continue
        link = await attach_link(
            user_id, RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=todo_id)
        )
        if link is not None:
            links[fact_id] = build_url(link.slug)
    return links


def reader_block(user: UserDocument, clock: UserClock) -> str:
    """Who the voice writes to: their name, timezone and time of day, and their onboarding profile."""
    preferences, _ = onboarding_preferences(user.onboarding)
    return "\n".join(
        [
            reader_line(display_first_name(user)),
            f"Their timezone: {user.timezone or Timezone.utc().value}.",
            f"Their time now: {clock.now_local:%-I:%M %p}.",
            *build_user_context_parts(preferences or {}),
        ]
    )


@dataclass(frozen=True)
class Writing:
    """What the written brief is held to: the values its slots render and the fact it must lead with."""

    values: SlotValues
    #: The lead's fact, which the message refers to by a slot; None without a lead, or for a
    #: winback or wind-down note.
    lead: int | None
    #: What recent briefs printed; a line of it said again is sent back.
    recent: RecentLines = field(default_factory=RecentLines)
    #: The facts the voice was shown; a claim of how often something happens must be among them.
    grounds: str = ""
    #: The apps the brief could not read: an answer that leaves one unnamed is sent back.
    unread: list[str] = field(default_factory=list)


_VOICED_FIELDS = ("headline", "lede", "caption", "message")
#: The voice's checked call, which names its log events and its wide-event fields.
_VOICE_CALL = "voice"


def _draft(voice: BriefVoice, values: SlotValues) -> BriefVoice:
    """Fill the voice's slots, each link as its phrase; raises ValidationError past a field's limit."""
    return BriefVoice.model_validate(
        {
            "mood": voice.mood,
            **{name: render_slots(getattr(voice, name), values, {}) for name in _VOICED_FIELDS},
        }
    )


_FREQUENCY_RE = re.compile(rf"\b({'|'.join(FREQUENCY_CLAIMS)})\b", re.IGNORECASE)
_NOT_A_WORD_RE = re.compile(r"[^\w\s]")


def recent_lines(briefs: list[BriefingModel]) -> RecentLines:
    """Return what the recent briefs printed, newest first, daily and weekly alike."""
    payloads = [brief.payload for brief in briefs]
    return RecentLines(
        headlines=[p.headline for p in payloads if p.headline],
        ledes=[p.lede for p in payloads if p.lede],
        captions=[p.caption for p in payloads if p.caption],
        openings=[opening_line(p.message) for p in payloads if p.message],
    )


def _plain(line: str) -> tuple[str, ...]:
    """Return a line as its words alone, so punctuation and case never hide a repeat."""
    return tuple(_NOT_A_WORD_RE.sub(" ", line).casefold().split())


def _printed_lines(draft: BriefVoice) -> dict[str, str]:
    return {
        "headline": draft.headline,
        "lede": draft.lede,
        "caption": draft.caption,
        "message's opening": opening_line(draft.message),
    }


def _repeat_problems(draft: BriefVoice, recent: RecentLines) -> list[str]:
    said = {_plain(line) for line in recent.every()}
    return [
        f"the {name} repeats a recent brief's line ({line!r}); write today's in fresh words"
        for name, line in _printed_lines(draft).items()
        if _plain(line) in said
    ]


def _unfounded_frequencies(line: str, grounds: str) -> list[str]:
    """Return each how-often claim in line that no fact makes, casefolded."""
    grounded = {claim.casefold() for claim in _FREQUENCY_RE.findall(grounds)}
    return [
        claim.casefold()
        for claim in _FREQUENCY_RE.findall(line)
        if claim.casefold() not in grounded
    ]


def _frequency_problems(name: str, line: str, grounds: str) -> list[str]:
    return [
        f"the {name} says how often something happens ({claim!r}) and no fact says "
        "so; say only what today's facts show"
        for claim in _unfounded_frequencies(line, grounds)
    ]


def _length_problems(exc: ValidationError) -> list[str]:
    errors: list[ErrorDetails] = exc.errors()
    return [f"the {error['loc'][0]} once its slots are filled: {error['msg']}" for error in errors]


def _field_problems(name: str, text: str, values: SlotValues) -> list[str]:
    """Name every way one voiced field's slots and claims break the facts they name."""
    problems = slot_problems(name, text, values)
    if name == "message":
        problems += claim_problems(name, text, values)
    return problems


def _held_to_facts(voice: BriefVoice, writing: Writing) -> BriefVoice | list[str]:
    """Return the voice rendered from its facts, or every way its slots, lead or lengths break them."""
    problems = [
        problem
        for name in _VOICED_FIELDS
        for problem in _field_problems(name, getattr(voice, name), writing.values)
    ]
    lead = writing.lead
    if lead is not None and lead not in referenced_facts(voice.message):
        problems.append(
            f"the message never refers to the lead, fact {lead} "
            f"({writing.values.facts[lead].title}); say it in your own words as "
            f"{LinkSlot('your phrase', lead)}"
        )
    if problems:
        return problems
    try:
        draft = _draft(voice, writing.values)
    except ValidationError as exc:
        return _length_problems(exc)
    said = _repeat_problems(draft, writing.recent) + [
        problem
        for name, line in _printed_lines(draft).items()
        for problem in _frequency_problems(name, line, writing.grounds)
    ]
    return said or draft


@dataclass(frozen=True)
class Voiced:
    """The checked voice as written, and its rendered draft."""

    written: BriefVoice
    draft: BriefVoice


# A sentence ends at . ! or ? (a closing quote or bracket may follow) before the next one's capital,
# unless the period closes a title or company abbreviation.
_TITLE_ABBREVIATIONS = ("Dr", "Mr", "Mrs", "Ms", "Prof", "St", "Inc", "Ltd", "vs")
_SENTENCE_BREAK = re.compile(
    r"(?<=[.!?])"
    + "".join(rf"(?<!\b{abbreviation}\.)" for abbreviation in _TITLE_ABBREVIATIONS)
    + r"[\"”’)]?\s+(?=[A-Z\[“\"‘(])"
)
_BULLET = re.compile(r"^\s*[-•*]\s+")


def _paragraph_problems(message: str) -> list[str]:
    """Name each line of the message holding more sentences than a bullet does; the greeting aside."""
    problems: list[str] = []
    lines = [line for line in message.splitlines() if line.strip()]
    for number, line in enumerate(lines, start=1):
        sentences = len(_SENTENCE_BREAK.split(_BULLET.sub("", line).strip()))
        greeted = number == 1 and not _BULLET.match(line)
        said = sentences - 1 if greeted else sentences
        if said > MESSAGE_LINE_MAX_SENTENCES:
            problems.append(
                f"the message's line {number} holds {said} sentences"
                f"{' after the greeting' if greeted else ''}; write one bullet per point, "
                "a sentence or two each"
            )
    return problems


def _unread_problems(message: str, unread: list[str]) -> list[str]:
    return [
        f"the message never names {app}, which this brief could not read; say so in your own words"
        for app in unnamed_unread(message, unread)
    ]


async def written_brief(user_id: str, prompt: str, writing: Writing) -> Voiced:
    """Voice the brief and hold it to its facts; return what the model wrote and its rendered draft.

    An unreadable reply, a bad slot, a missing lead, an unread app left unnamed or an overlong
    field is sent back to the model with the problems named; past the last attempt the run fails
    and nothing is sent.
    """

    async def held(voice: BriefVoice) -> Voiced | Rejected[BriefVoice]:
        checked = _held_to_facts(voice, writing)
        if isinstance(checked, BriefVoice):
            problems = _paragraph_problems(checked.message) + _unread_problems(
                checked.message, writing.unread
            )
            if not problems:
                return Voiced(voice, checked)
        else:
            problems = checked
        note = voice_correction_note(problems, voice.model_dump_json(indent=2))
        return Rejected(problems, note, voice)

    return await checked_structured_call(
        user_id,
        prompt,
        CheckedCall(
            name=_VOICE_CALL,
            schema=BriefVoice,
            label=BRIEF_VOICE_LABEL,
            attempts=MAX_VOICE_ATTEMPTS,
            check=held,
            unreadable=voice_unreadable_note,
            salvage=None,
        ),
    )


@dataclass(frozen=True)
class Prose:
    """The voice as written, its rendered draft, and the address of each fact its message links."""

    written: BriefVoice
    draft: BriefVoice
    links: dict[int, str]
