"""The one question a look at a thread asks the model, and what code holds its answer to."""

import re

from app.agents.prompts.mail_thread_prompts import (
    MAIL_THREAD_PROMPT,
    MAIL_THREAD_REJECTED,
    MAIL_THREAD_UNREADABLE,
    MAIL_THREAD_USER_WROTE_LAST,
)
from app.constants.mail_threads import MAIL_THREAD_LABEL
from app.models.mail_thread_models import (
    DraftChange,
    MailDecision,
    OfferedTime,
    ReplyNeeds,
    ThreadState,
    TimeFit,
)
from app.services.calendar_events import Span
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.services.mail.own_mail import mailbox
from app.services.tasks.jobs.mail_thread.drafts import participants
from app.services.tasks.jobs.mail_thread.facts import MailFacts, written_out, written_times
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from app.services.tasks.jobs.mail_thread.wording import rules_of_the_words
from app.services.tasks.jobs.shape import JobRun

_ATTEMPTS = 3
#: "[your name]", "[insert link]": a blank the model left for someone else to fill.
_PLACEHOLDER = re.compile(
    r"\[(?:your|insert|add|name|date|time|link|company|phone)\b[^\]]*\]", re.IGNORECASE
)
_STANDINGS = {
    DraftStanding.NONE: "There is no draft on the thread.",
    DraftStanding.OURS: "The unsent draft on the thread is GAIA's and the user has not touched it.",
    DraftStanding.THEIRS: "The unsent draft on the thread is the user's own: it stays as it is, so keep.",
    DraftStanding.TURNED_DOWN: (
        "The user threw away the draft GAIA wrote for the newest message: they want none, so keep."
    ),
}
#: The same for a new mail GAIA drafted because the thread sent the user on to somebody else.
_NEW_MAIL_STANDINGS = {
    DraftStanding.OURS: (
        "The new mail GAIA drafted for this, below, waits unsent and the user has not touched it."
    ),
    DraftStanding.THEIRS: (
        "The new mail GAIA drafted for this, below, waits unsent. The user changed it: it stays as "
        "it is, so keep."
    ),
    DraftStanding.SENT: (
        "The user has sent the new mail GAIA drafted for this, below. What comes of it is followed "
        "on its own, so judge what is left on this thread alone."
    ),
}


async def decide(wake: JobRun, facts: MailFacts) -> MailDecision:
    """Put the facts of one look to the model; the thread itself is fenced as outside data."""
    fence = untrusted_fence()
    here = wake.now.astimezone(wake.zone)
    parts = [
        f"THE USER\n{wake.user.name or 'Unnamed'} <{wake.user.email}>. It is {here:%A %d %B %Y, %H:%M} for them.",
        f"What GAIA knows of them:\n{facts.about_user}" if facts.about_user else "",
        "THEIR INSTRUCTIONS, later ones first when they disagree\n"
        + "\n---\n".join(facts.instructions)
        if facts.instructions
        else "",
        f"NOTES FROM EARLIER LOOKS\n{facts.notes}" if facts.notes else "",
        f"THIS TASK IS DUE on {wake.task.due_on:%A %d %B %Y}." if wake.task.due_on else "",
        "THEY ANSWERED YOUR QUESTION\n" + "\n".join(facts.answers) if facts.answers else "",
        f"YOU ASKED THEM, and they have not answered yet\n{facts.open_question}"
        if facts.open_question
        else "",
        "THEY WANT A LOOK NOW: tell them where it stands." if facts.was_asked_for else "",
        f"THE DRAFT\n{_draft_as_it_stands(facts)}",
        "A NUDGE IS DUE: nobody has answered the user's last message."
        if facts.nudge_due
        else "No nudge is due.",
        MAIL_THREAD_USER_WROTE_LAST if _has_their_word(facts) else "",
        f"THEIR NEXT BRIEF comes {facts.next_brief.astimezone(wake.zone):%A %d %B, %H:%M}."
        if facts.next_brief is not None
        else "They get no brief; take tomorrow 9:00 for it.",
        f"WHEN THEY ARE FREE, on their clock\n{written_times(facts.free)}",
        f"THE THREAD, oldest first\n{fence}\n{written_out(facts.messages)}\n{fence}",
        f"THE NEW MAIL, on a thread of its own\n{fence}\n{written_out(facts.new_mail)}\n{fence}"
        if facts.new_mail
        else "",
    ]
    prompt = MAIL_THREAD_PROMPT + "\n\n".join(part for part in parts if part)

    async def _held(decision: MailDecision) -> MailDecision | Rejected[MailDecision]:
        problems = problems_with(decision, facts, signs_as=wake.user.name)
        if not problems:
            return decision
        listed = "\n".join(f"- {problem}" for problem in problems)
        return Rejected(problems, MAIL_THREAD_REJECTED.format(problems=listed))

    return await checked_structured_call(
        wake.task.user_id,
        prompt,
        CheckedCall(
            area="mail_thread",
            name="look",
            schema=MailDecision,
            label=MAIL_THREAD_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=lambda problems, reply: MAIL_THREAD_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            salvage=None,
        ),
    )


def _draft_as_it_stands(facts: MailFacts) -> str:
    said = _NEW_MAIL_STANDINGS.get(facts.standing) if facts.new_mail else None
    return said or _STANDINGS[facts.standing]


def _has_their_word(facts: MailFacts) -> bool:
    """Whether the user wrote last and nothing gives GAIA something new to say after it."""
    has_more = facts.nudge_due or facts.answers or facts.was_asked_for
    return facts.newest.is_own and not has_more


def problems_with(decision: MailDecision, facts: MailFacts, *, signs_as: str | None) -> list[str]:
    """List what in a decision contradicts itself or the facts."""
    writes = decision.draft is DraftChange.WRITE
    # What they promised in it is owed too, but it is theirs to send.
    users_word_is_last = _has_their_word(facts)
    is_owed_a_reply = decision.state is ThreadState.NEEDS_REPLY and not users_word_is_last
    needs_answer = is_owed_a_reply and decision.reply_needs is ReplyNeeds.THEIR_ANSWER
    asks = bool(decision.question.strip())
    is_reply = writes and not decision.write_to.strip()
    rules = {
        "draft is write but draft_text is empty": writes and not decision.draft_text.strip(),
        "the user wrote last, so nobody waits for a reply from you to write or ask about: keep or "
        "remove the draft, and leave question empty": users_word_is_last
        and decision.state is ThreadState.NEEDS_REPLY
        and (writes or asks),
        "draft_text announces something and then ends: put it in, or write no draft": writes
        and _ends_on_an_announcement(decision.draft_text, signs_as),
        f"draft_text announces what is not in it ({decision.announced_but_missing.strip()}): write "
        "only what is there, or ask the user for the rest": writes
        and bool(decision.announced_but_missing.strip()),
        "draft_text has a blank for someone to fill; ask for what is missing in question instead": writes
        and _PLACEHOLDER.search(decision.draft_text) is not None,
        f"a {decision.state} thread gets no reply draft": is_reply
        and decision.state in (ThreadState.DONE, ThreadState.ACTION_NEEDED),
        "no nudge is due, so a waiting thread gets no draft": is_reply
        and decision.state is ThreadState.WAITING_FOR_REPLY
        and not facts.nudge_due,
        "a reply is owed that needs their_answer: write no draft, and ask for it in question": needs_answer
        and (writes or not (asks or facts.open_question)),
        f"the reply needs {decision.reply_needs}, so there is nothing to ask: leave question empty": is_owed_a_reply
        and not needs_answer
        and asks,
        f"a reply is owed that needs {decision.reply_needs}, and there is no draft: write it": is_owed_a_reply
        and not needs_answer
        and not writes
        and facts.standing in (DraftStanding.NONE, DraftStanding.SENT),
        "tell_now is true but message is empty": decision.tell_now and not decision.message.strip(),
        "a done thread asks nothing of the user, so tell_now is false": decision.tell_now
        and decision.state is ThreadState.DONE
        and not (facts.answers or facts.was_asked_for),
        "now_true is empty": not decision.now_true.strip(),
        "log is empty": not decision.log.strip(),
    }
    rules |= _rules_of_a_new_mail(decision, facts) | rules_of_the_words(decision, facts)
    rules |= _rules_of_the_times(decision, facts)
    return [problem for problem, broken in rules.items() if broken]


def _rules_of_a_new_mail(decision: MailDecision, facts: MailFacts) -> dict[str, bool]:
    """Return what does not hold of a draft to somebody the thread sent the user on to."""
    is_written = decision.draft is DraftChange.WRITE and bool(decision.write_to.strip())
    is_waiting = (
        bool(facts.new_mail)
        and facts.standing is not DraftStanding.SENT
        and decision.draft is not DraftChange.REMOVE
    )
    address = mailbox(decision.write_to)
    return {
        "the new mail is not sent yet, so this is needs_reply until it is": (
            is_written or is_waiting
        )
        and decision.state is not ThreadState.NEEDS_REPLY,
        f"write_to is no address you were given ({decision.write_to}): ask for it in question": is_written
        and ("@" not in address or address not in _all_that_was_said(facts)),
        f"{address} is on this thread, so a reply reaches them: leave write_to empty": is_written
        and address in participants(facts),
    }


def _rules_of_the_times(decision: MailDecision, facts: MailFacts) -> dict[str, bool]:
    """Return which offered times the model read differently from the calendar."""
    if facts.free is None:
        return {}
    rules: dict[str, bool] = {}
    for offered in decision.times_offered:
        is_free = _is_inside(offered, facts.free)
        said = f"{offered.starts:%a %d %b, %H:%M}"
        rules[
            f"{said} is inside a time listed as free, so it is free, and the reply can take it"
        ] = is_free and offered.fit is TimeFit.NOT_FREE
        rules[f"{said} is not inside a time listed as free, so it is not_free"] = (
            not is_free and offered.fit is TimeFit.FREE
        )
    return rules


def _is_inside(offered: OfferedTime, free: list[Span]) -> bool:
    """Whether a meeting can start then, both on the user's clock."""
    return any(
        starts.replace(tzinfo=None) <= offered.starts < ends.replace(tzinfo=None)
        for starts, ends in free
    )


def _all_that_was_said(facts: MailFacts) -> str:
    """Return every word a look was given, for finding an address in."""
    said = (written_out(facts.messages), *facts.instructions, *facts.answers, facts.notes)
    # pragma: no mutate start — an address never runs over a line break, so what joins them says nothing
    return "\n".join((*said, facts.about_user)).casefold()
    # pragma: no mutate end


def _ends_on_an_announcement(text: str, signs_as: str | None) -> bool:
    """Whether a line like "Here is what you asked for:" is followed by nothing but a sign-off."""
    # pragma: no mutate start — no line of a mail is the word a mutant puts for a missing name
    names = {name.casefold() for name in (signs_as or "").split()}
    # pragma: no mutate end
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    def _signs_off(line: str) -> bool:
        return line.endswith(",") or {word.casefold() for word in line.split()} <= names

    return any(
        line.endswith(":") and all(map(_signs_off, lines[n:])) for n, line in enumerate(lines, 1)
    )
