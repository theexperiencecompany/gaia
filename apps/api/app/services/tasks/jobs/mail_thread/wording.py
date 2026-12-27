"""The words a thread's ask is shown in, held to what was really read: a line, a question, and the proof of its facts."""

from collections.abc import Iterator
from datetime import datetime
from email.utils import parseaddr, parsedate_to_datetime
import re

from app.constants.mail_threads import (
    BECAUSE_MAX_CHARS,
    CALENDAR_SOURCE,
    CHOICE_MAX_CHARS,
    CHOICES_MAX,
    CHOICES_MIN,
    HAPPENED_MAX_CHARS,
    QUESTION_MAX_CHARS,
    SEND_QUESTION_MAX_CHARS,
    THEIR_WORDS_MAX_CHARS,
)
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.mail_thread_models import DraftChange, MailDecision, StatedFact, ThreadState
from app.models.task_ask_models import AskFact, AskMail
from app.services.composio.custom_tools.gmail_constants import GMAIL_DRAFT_LABEL, GMAIL_SENT_LABEL
from app.services.tasks.jobs.mail_thread.drafts import is_answered, kept_draft
from app.services.tasks.jobs.mail_thread.facts import MailFacts, file_name, written_times
from app.services.tasks.jobs.mail_thread.standing import DraftStanding

_NUMBER = r"\d+(?:[.,]\d+|\s\d{3}(?!\d))*"
_ANY_NUMBER = re.compile(_NUMBER)
#: An amount or a share: what a wrong digit in costs the user most.
_AMOUNT = re.compile(rf"[$€£¥₹]\s?{_NUMBER}|{_NUMBER}\s?(?:%|percent\b|[$€£¥₹])", re.IGNORECASE)
_NOT_A_DIGIT = re.compile(r"\D")
_NO_CENTS = re.compile(r"[.,]00(?=\D*$)")
#: Characters mail programs and models write differently for the same thing.
_SAME = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "\u00a0": " "})
_BREAKS = re.compile(r"\s+")
_SPACE = " "
#: What a quote is wrapped in or ends on, which says nothing of whether it is one.
_EDGES = "\"' ."
_QUOTED_LINE = re.compile(r"^[>\s]+", re.MULTILINE)


def has_draft_to_send(decision: MailDecision, facts: MailFacts) -> bool:
    """Whether the look leaves a mail of GAIA's that waits for the user to send it."""
    return decision.draft is DraftChange.WRITE or still_fits(decision, facts)


def still_fits(decision: MailDecision, facts: MailFacts) -> bool:
    """Whether the mail GAIA wrote before is untouched and still the one to send."""
    ours = kept_draft(facts) if facts.standing is DraftStanding.OURS else None
    if ours is None or is_answered(ours, decision, facts):
        return False
    is_owed = decision.state in (ThreadState.NEEDS_REPLY, ThreadState.WAITING_FOR_REPLY)
    return is_owed and decision.draft is DraftChange.KEEP


def rules_of_the_words(decision: MailDecision, facts: MailFacts) -> dict[str, bool]:
    """Return what does not hold of the lines the user reads of a thread that waits for them."""
    sends = has_draft_to_send(decision, facts)
    asks = bool(decision.question.strip())
    happened, send_question = decision.happened.strip(), decision.send_question.strip()
    because, their_words = decision.because.strip(), decision.their_words.strip()
    waits = sends or asks
    unproven = _unproven_amounts(decision, facts) if waits else []
    return {
        "something waits for the user, so say in happened what happened": waits and not happened,
        f"happened is {len(happened)} characters: say it in {HAPPENED_MAX_CHARS}": len(happened)
        > HAPPENED_MAX_CHARS,
        "happened says what happened and asks nothing": happened.endswith("?"),
        "a draft of yours waits, so say in send_question what sending it comes to": sends
        and not send_question,
        f"send_question is {len(send_question)} characters: ask it in {SEND_QUESTION_MAX_CHARS}": len(
            send_question
        )
        > SEND_QUESTION_MAX_CHARS,
        f"because is {len(because)} characters: say it in {BECAUSE_MAX_CHARS}": len(because)
        > BECAUSE_MAX_CHARS,
        f"their_words is {len(their_words)} characters: copy {THEIR_WORDS_MAX_CHARS} at most": len(
            their_words
        )
        > THEIR_WORDS_MAX_CHARS,
        f"question is {len(decision.question)} characters: ask it in {QUESTION_MAX_CHARS}": len(
            decision.question
        )
        > QUESTION_MAX_CHARS,
        f"nothing you were given says {', '.join(unproven)}: leave it out, or give the words it was "
        "worked out from in facts, copied letter for letter": bool(unproven),
    }


def choices_of(decision: MailDecision) -> list[str]:
    """Return the answers a question offers to pick from; none unless there are a few short ones."""
    offered = list(dict.fromkeys(choice.strip() for choice in decision.choices if choice.strip()))
    is_a_few = CHOICES_MIN <= len(offered) <= CHOICES_MAX
    return offered if is_a_few and all(len(c) <= CHOICE_MAX_CHARS for c in offered) else []


def mail_that_came_in(decision: MailDecision, facts: MailFacts) -> AskMail | None:
    """Return the mail that asks for something, with its own words for it; None when no mail says them."""
    said = decision.their_words.strip()
    message = _mail_that_says(said, facts) if said else None
    if message is None:
        return None
    return AskMail(
        from_name=_name_of(message.sender),
        from_address=message.from_address,
        said=said,
        body=(message.body or message.snippet).strip(),
        at=_sent_at(message),
    )


def _mail_that_says(words: str, facts: MailFacts) -> GmailMessageView | None:
    """Return the newest mail from somebody else that holds these words."""
    not_theirs = {GMAIL_DRAFT_LABEL, GMAIL_SENT_LABEL}
    return next(
        (
            message
            for message in reversed(facts.messages)
            if not_theirs.isdisjoint(message.labels) and _says(message, _plain(words))
        ),
        None,
    )


def proven_facts(decision: MailDecision, facts: MailFacts, *, mail: str | None) -> list[AskFact]:
    """Return the facts the user can check in the lines they read, or in the mail that waits with them."""
    shown = [_plain(line) for line in (*_lines_of(decision), mail) if line is not None]
    return [
        source
        for fact in decision.facts
        if any(_plain(fact.text) in line for line in shown)
        and (source := _source_of(fact, facts)) is not None
    ]


def _lines_of(decision: MailDecision) -> list[str]:
    """Return what the user reads of an ask before the mail itself."""
    return [decision.happened, decision.send_question, decision.question, decision.because]


def _unproven_amounts(decision: MailDecision, facts: MailFacts) -> list[str]:
    """Return each amount the user would read that nobody named and no fact with a source accounts for."""
    named = {_digits(number) for said in _all_read(facts) for number in _ANY_NUMBER.findall(said)}
    worked_out = {
        _digits(number)
        for fact in decision.facts
        if _source_of(fact, facts) is not None
        for number in _ANY_NUMBER.findall(fact.text)
    }
    return [
        amount
        for line in _lines_of(decision)
        for amount in _AMOUNT.findall(line)
        if _digits(amount) not in named | worked_out
    ]


def _digits(amount: str) -> str:
    """Return an amount's digits alone, cents that are nothing left out, however it is written."""
    return _NOT_A_DIGIT.sub("", _NO_CENTS.split(amount)[0])


def _source_of(fact: StatedFact, facts: MailFacts) -> AskFact | None:
    """Find the words a fact comes from in what was read; the newest mail that says them counts."""
    said = _plain(fact.said)
    if not said:
        return None
    for message in reversed([*facts.messages, *facts.new_mail]):
        if GMAIL_DRAFT_LABEL not in message.labels and _says(message, said):
            return AskFact(
                text=fact.text.strip(),
                said=fact.said.strip(),
                said_by=_name_of(message.sender),
                is_own=GMAIL_SENT_LABEL in message.labels,
                said_at=_sent_at(message),
            )
    kept = AskFact(text=fact.text.strip(), said=fact.said.strip())
    if any(said in _plain(known) for known in _known(facts)):
        return kept
    is_a_free_time = bool(facts.free) and said in _plain(written_times(facts.free))
    return kept.model_copy(update={"said_by": CALENDAR_SOURCE}) if is_a_free_time else None


def _all_read(facts: MailFacts) -> Iterator[str]:
    for message in (*facts.messages, *facts.new_mail):
        yield from _words_of(message)
    yield from _known(facts)


def _known(facts: MailFacts) -> tuple[str, ...]:
    """Return what a look knows from anywhere but the mail."""
    return (*facts.answers, *facts.instructions, facts.notes, facts.about_user)


def _words_of(message: GmailMessageView) -> tuple[str, ...]:
    """Return a mail's subject, its text and the name of each file on it."""
    return message.subject, message.body or message.snippet, *map(file_name, message.attachments)


def _says(message: GmailMessageView, plain: str) -> bool:
    return any(plain in _plain(part) for part in _words_of(message))


def _name_of(sender: str) -> str:
    name, address = parseaddr(sender)
    return name or address


def _sent_at(message: GmailMessageView) -> datetime | None:
    try:
        return parsedate_to_datetime(message.time)
    except ValueError:
        return None


def _plain(words: str) -> str:
    """Return words as they are compared: one case, one kind of quote and dash, no line breaks."""
    alike = _QUOTED_LINE.sub("", words.translate(_SAME)).casefold()
    return _BREAKS.sub(_SPACE, alike).strip(_EDGES)
