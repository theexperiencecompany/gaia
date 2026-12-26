"""The parts of following a mail thread that code alone decides: times, whose draft it is, who it goes to, what an answer may say."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.constants.mail_threads import THREAD_QUIET
from app.constants.tasks import RunCause, TaskAssignee, TaskFlag
from app.models.composio_schemas.gmail import GmailHeader, GmailMessageView
from app.models.mail_thread_models import (
    DraftChange,
    MailDecision,
    MailThread,
    SavedDraft,
    ThreadState,
)
from app.models.task_models import TaskDocument, TaskRunDocument
from app.models.user_models import UserDocument
from app.services.mail.thread_reader import HeadMessage, ThreadHead
from app.services.tasks.jobs.mail_thread.deciding import problems_with
from app.services.tasks.jobs.mail_thread.drafts import addressed_to, kept_draft, new_mail_to
from app.services.tasks.jobs.mail_thread.facts import (
    MailFacts,
    _is_a_look_of_somebodys,
    _is_news,
    _is_nudge_due,
    thread_of,
    written_out,
    written_times,
)
from app.services.tasks.jobs.mail_thread.standing import DraftStanding, draft_standing
from app.services.tasks.jobs.mail_thread.sweep import _went_quiet
from app.services.tasks.jobs.mail_thread.timing import closes_at, nudge_at
from app.services.tasks.jobs.shape import JobRun
from app.utils.timezone import Timezone

pytestmark = pytest.mark.unit

ZONE = Timezone.parse_strict("Asia/Kolkata").tzinfo
#: Wednesday, 15:30 in Kolkata.
WEDNESDAY = datetime(2027, 1, 6, 10, 0, tzinfo=UTC)
DAY = timedelta(days=1)
TASK = "6a86d47d4d42eebf6a5670b3"


def _nine(day: int) -> datetime:
    return datetime(2027, 1, day, 9, 0, tzinfo=ZONE)


@pytest.mark.parametrize(
    ("asked_at", "now", "nudged"),
    [
        # Three business days on, over the weekend.
        (WEDNESDAY, WEDNESDAY, _nine(11)),
        (WEDNESDAY - 2 * DAY, WEDNESDAY - 2 * DAY, _nine(7)),
        # Asked on a Saturday: Monday is the first day that counts.
        (WEDNESDAY + 3 * DAY, WEDNESDAY + 3 * DAY, _nine(13)),
        # Due this very minute is over already.
        (WEDNESDAY - 30 * DAY, _nine(7), _nine(8)),
        # Long overdue: the next business morning, never one that is over.
        (WEDNESDAY - 30 * DAY, WEDNESDAY, _nine(7)),
        (WEDNESDAY - 30 * DAY, WEDNESDAY + 2 * DAY, _nine(11)),
        # Late evening in UTC is already the next day in Kolkata.
        (
            datetime(2027, 1, 6, 20, 0, tzinfo=UTC),
            datetime(2027, 1, 6, 20, 0, tzinfo=UTC),
            _nine(12),
        ),
    ],
)
def test_an_unanswered_message_is_nudged_some_business_mornings_on(
    asked_at: datetime, now: datetime, nudged: datetime
) -> None:
    assert nudge_at(asked_at, now, ZONE) == nudged


@pytest.mark.parametrize(
    ("state", "act_by", "nudge", "closes"),
    [
        (ThreadState.NEEDS_REPLY, None, None, WEDNESDAY + THREAD_QUIET),
        (ThreadState.DONE, None, None, WEDNESDAY + THREAD_QUIET),
        (ThreadState.WAITING_FOR_REPLY, None, _nine(11), _nine(11) + THREAD_QUIET),
        (ThreadState.WAITING_FOR_REPLY, None, None, WEDNESDAY + THREAD_QUIET),
        # Something to do is over the day after its deadline, near or far.
        (ThreadState.ACTION_NEEDED, date(2027, 1, 7), None, datetime(2027, 1, 9, tzinfo=ZONE)),
        (ThreadState.ACTION_NEEDED, date(2027, 2, 20), None, datetime(2027, 2, 22, tzinfo=ZONE)),
        # Over this very minute: a deadline two days back at midnight.
        (ThreadState.ACTION_NEEDED, date(2027, 1, 4), None, WEDNESDAY + THREAD_QUIET),
        # A deadline that is over holds nothing.
        (ThreadState.ACTION_NEEDED, date(2027, 1, 2), None, WEDNESDAY + THREAD_QUIET),
        # A reply stays owed for its week, and until its day when that is later.
        (ThreadState.NEEDS_REPLY, date(2027, 1, 7), None, WEDNESDAY + THREAD_QUIET),
        (ThreadState.NEEDS_REPLY, date(2027, 1, 20), None, datetime(2027, 1, 22, tzinfo=ZONE)),
    ],
)
def test_a_thread_is_let_go_when_its_state_says(
    state: ThreadState, act_by: date | None, nudge: datetime | None, closes: datetime
) -> None:
    assert closes_at(state, WEDNESDAY, ZONE, act_by=act_by, nudge=nudge) == closes


def test_something_whose_day_ends_this_very_minute_gets_its_week() -> None:
    midnight = datetime(2027, 1, 6, tzinfo=ZONE)
    closes = closes_at(ThreadState.ACTION_NEEDED, midnight, ZONE, act_by=date(2027, 1, 4))
    assert closes == midnight + THREAD_QUIET


@pytest.mark.parametrize(
    ("flags", "quiet_for", "gone"),
    [
        ([TaskFlag.NEEDS_REPLY], THREAD_QUIET, True),
        ([TaskFlag.NEEDS_REPLY], THREAD_QUIET - timedelta(seconds=1), False),
        ([], THREAD_QUIET, True),
        # A wait is let go a week after the nudge it would have had.
        ([TaskFlag.WAITING_FOR_REPLY], THREAD_QUIET, False),
    ],
)
def test_a_thread_never_read_before_went_quiet_once_its_time_is_up(
    flags: list[TaskFlag], quiet_for: timedelta, gone: bool
) -> None:
    task = TaskDocument(
        id="6a86d47d4d42eebf6a5670b3", user_id="u1", title="T", assignee="gaia", flags=flags
    )
    newest = HeadMessage(id="m1", at=WEDNESDAY, is_own=False, from_gaia=False)
    assert _went_quiet(task, newest, ZONE, WEDNESDAY + quiet_for) is gone


def test_a_nudge_that_is_past_still_leaves_a_week_from_now() -> None:
    closes = closes_at(ThreadState.WAITING_FOR_REPLY, WEDNESDAY, ZONE, nudge=WEDNESDAY - 3 * DAY)
    assert closes == WEDNESDAY + THREAD_QUIET


def _head(newest: str = "m2", draft: str | None = None) -> ThreadHead:
    message = HeadMessage(id=newest, at=WEDNESDAY, is_own=False, from_gaia=False)
    return ThreadHead((message,), draft)


OURS = MailThread(
    last_message_id="m2",
    draft=SavedDraft(draft_id="r1", draft_message_id="d1", draft_for="m2"),
)


@pytest.mark.parametrize(
    ("kept", "head", "standing"),
    [
        (None, _head(), DraftStanding.NONE),
        (None, _head(draft="d9"), DraftStanding.THEIRS),
        (MailThread(last_message_id="m2"), _head(draft="d9"), DraftStanding.THEIRS),
        (OURS, _head(draft="d1"), DraftStanding.OURS),
        (OURS, _head(draft="d2"), DraftStanding.THEIRS),
        (OURS, _head(), DraftStanding.TURNED_DOWN),
        # Thrown away, and then something new came: that may be drafted for.
        (OURS, _head(newest="m3"), DraftStanding.NONE),
    ],
)
def test_a_draft_is_gaias_only_while_nobody_touched_it(
    kept: MailThread | None, head: ThreadHead, standing: DraftStanding
) -> None:
    assert draft_standing(kept, head) is standing


def _look(cause: RunCause = RunCause.SCHEDULE, *, retry_of: str | None = None) -> JobRun:
    """Return a run of a thread's task on Wednesday, started for that reason."""
    task = TaskDocument(
        id=TASK,
        user_id="u1",
        title="T",
        assignee=TaskAssignee.GAIA,
        created_at=WEDNESDAY,
        updated_at=WEDNESDAY,
    )
    run = TaskRunDocument(
        id="r1",
        user_id="u1",
        task_id=TASK,
        status="running",
        cause=cause,
        started_at=WEDNESDAY,
        lease_expires_at=WEDNESDAY + DAY,
        retry_of_id=retry_of,
        attempt=1 if retry_of is None else 2,
    )
    return JobRun(
        task=task,
        run=run,
        events=[],
        user=UserDocument(id=TASK, email="me@acme.dev"),
        now=WEDNESDAY,
    )


def _newest(id_: str = "m1", *, ago: timedelta = DAY, own: bool = False) -> HeadMessage:
    return HeadMessage(id=id_, at=WEDNESDAY - ago, is_own=own, from_gaia=False)


def test_a_task_that_follows_no_thread_is_a_fault() -> None:
    with pytest.raises(ValueError, match=f"^task {TASK} follows no thread$"):
        thread_of(_look().task)


@pytest.mark.parametrize(
    ("newest", "kept", "is_news"),
    [
        (_newest("m2"), MailThread(last_message_id="m1"), True),
        (_newest("m1"), MailThread(last_message_id="m1"), False),
        # Never read before: only what came in the last day.
        (_newest(ago=DAY - timedelta(minutes=1)), None, True),
        (_newest(ago=DAY), None, False),
    ],
)
def test_mail_is_news_until_a_look_has_dealt_with_it(
    newest: HeadMessage, kept: MailThread | None, is_news: bool
) -> None:
    assert _is_news(_look(), newest, kept) is is_news


READ = MailThread(last_message_id="m1")


@pytest.mark.parametrize(
    ("cause", "newest", "kept", "is_due"),
    [
        (RunCause.SCHEDULE, _newest(own=True), READ, True),
        (RunCause.EVENT, _newest(own=True), READ, False),
        (RunCause.SCHEDULE, _newest(), READ, False),
        (RunCause.SCHEDULE, _newest(own=True), None, False),
        (RunCause.SCHEDULE, _newest("m2", own=True), READ, False),
        (
            RunCause.SCHEDULE,
            _newest(own=True),
            MailThread(last_message_id="m1", nudged_for="m1"),
            False,
        ),
    ],
)
def test_a_nudge_is_due_when_the_look_for_an_unanswered_message_comes(
    cause: RunCause, newest: HeadMessage, kept: MailThread | None, is_due: bool
) -> None:
    assert _is_nudge_due(_look(cause), newest, kept) is is_due


@pytest.mark.parametrize(
    ("look", "kept", "is_theirs"),
    [
        (_look(), READ, True),
        (_look(RunCause.EVENT), READ, False),
        (_look(), None, False),
        (_look(retry_of="r0"), READ, True),
        (_look(), MailThread(last_message_id="m1", nudged_for="m1"), True),
        # A nudge that broke off once written, tried again.
        (_look(retry_of="r0"), MailThread(last_message_id="m1", nudged_for="m1"), False),
    ],
)
def test_a_planned_look_that_is_no_nudge_is_one_somebody_asked_for(
    look: JobRun, kept: MailThread | None, is_theirs: bool
) -> None:
    assert _is_a_look_of_somebodys(look, _newest(), kept) is is_theirs


def _view(id_: str, sender: str, **said: object) -> GmailMessageView:
    return GmailMessageView.model_validate(
        {
            "id": id_,
            "thread_id": "t1",
            "sender": sender,
            "from_address": sender,
            "to": "Me <me@acme.dev>",
            "subject": "Floor plan",
            "snippet": "",
            "time": "Wed, 6 Jan 2027",
            "is_read": True,
            "attachments": [],
            "labels": ["INBOX"],
            "cc": "",
            "bcc": "",
            "body": "Hi",
            **said,
        }
    )


def _facts(
    *messages: GmailMessageView,
    newest_is_own: bool = False,
    standing: DraftStanding = DraftStanding.NONE,
    nudge_due: bool = False,
    own_address: str | None = "me@acme.dev",
    new_mail: Sequence[GmailMessageView] = (),
    kept: MailThread | None = None,
) -> MailFacts:
    newest = messages[-1].id if messages else "m1"
    return MailFacts(
        newest=HeadMessage(id=newest, at=WEDNESDAY, is_own=newest_is_own, from_gaia=False),
        kept=kept,
        standing=standing,
        is_news=True,
        nudge_due=nudge_due,
        was_asked_for=False,
        answers=(),
        open_question=None,
        messages=list(messages),
        new_mail=list(new_mail),
        instructions=(),
        notes="",
        about_user="",
        free=None,
        own_address=own_address,
        next_brief=None,
    )


def test_a_reply_goes_to_whoever_wrote_last_and_keeps_the_rest_in_copy() -> None:
    last = _view(
        "m1", "Priya <Priya@Lakeside.in>", to="Me <me@acme.dev>, Raj <raj@x.co>", cc="Al <al@y.co>"
    )
    reply = addressed_to(_facts(last))
    assert (reply.to, reply.cc, reply.subject) == (
        ("priya@lakeside.in",),
        ("raj@x.co", "al@y.co"),
        "Re: Floor plan",
    )


def test_a_reply_goes_where_the_sender_asked_for_it() -> None:
    asks = [GmailHeader(name="Reply-To", value="Deals <deals@lakeside.in>")]
    reply = addressed_to(_facts(_view("m1", "noreply@lakeside.in", headers=asks)))
    assert reply.to == ("deals@lakeside.in",)


def test_a_nudge_goes_again_to_whom_the_user_wrote() -> None:
    sent = _view(
        "m2",
        "Me <me@acme.dev>",
        to="Priya <priya@lakeside.in>",
        cc="me@acme.dev, al@y.co",
        labels=["SENT"],
        subject="RE: Floor plan",
    )
    reply = addressed_to(_facts(_view("m1", "priya@lakeside.in"), sent, newest_is_own=True))
    assert (reply.to, reply.cc, reply.subject) == (
        ("priya@lakeside.in",),
        ("al@y.co",),
        "RE: Floor plan",
    )


def test_a_draft_on_the_thread_is_nobodys_last_word() -> None:
    draft = _view("d1", "me@acme.dev", to="wrong@x.co", labels=["DRAFT"])
    facts = _facts(_view("m1", "priya@lakeside.in"), draft)
    newest = HeadMessage(id="m1", at=WEDNESDAY, is_own=False, from_gaia=False)
    assert addressed_to(replace(facts, newest=newest)).to == ("priya@lakeside.in",)


def test_a_thread_with_nobody_else_on_it_gets_no_reply() -> None:
    with pytest.raises(ValueError) as refused:
        addressed_to(_facts(_view("m1", "me@acme.dev")))
    assert str(refused.value) == "nobody on the thread to write to"


def test_the_users_other_addresses_are_never_written_to() -> None:
    from_work = _view("m1", "Me <me@work.dev>", to="priya@lakeside.in", labels=["SENT"])
    unsent = _view("d1", "Me <me@home.dev>", to="priya@lakeside.in", labels=["DRAFT"])
    last = _view(
        "m2", "priya@lakeside.in", to="me@acme.dev, me@work.dev", cc="me@home.dev, al@y.co"
    )
    reply = addressed_to(_facts(from_work, unsent, last))
    assert (reply.to, reply.cc) == (("priya@lakeside.in",), ("al@y.co",))


def test_a_message_gone_since_the_look_began_leaves_the_last_one_sent_to_answer() -> None:
    facts = _facts(_view("m1", "priya@lakeside.in"), _view("d1", "me@acme.dev", labels=["DRAFT"]))
    gone = HeadMessage(id="m9", at=WEDNESDAY, is_own=False, from_gaia=False)
    assert addressed_to(replace(facts, newest=gone)).to == ("priya@lakeside.in",)


def _decision(**said: object) -> MailDecision:
    return MailDecision.model_validate(
        {
            "state": "needs_reply",
            "act_by": None,
            "known": "Thursday",
            "reply_needs": "nothing",
            "times_offered": [],
            "draft": "write",
            "write_to": "",
            "draft_text": "Thursday works.",
            "commits": False,
            "reply_kind": "other",
            "announced_but_missing": "",
            "question": "",
            "happened": "She asked for a day.",
            "send_question": "Say Thursday works?",
            "choices": [],
            "because": "",
            "their_words": "",
            "facts": [],
            "tell_now": False,
            "message": "",
            "waiting_for": "",
            "now_true": "She asked for a day.",
            "log": "Asked for a day",
            "work": "",
            **said,
        }
    )


@pytest.mark.parametrize(
    ("said", "problem"),
    [
        ({"draft_text": " "}, "draft is write but draft_text is empty"),
        (
            {"draft_text": "Best, [Your name]"},
            "draft_text has a blank for someone to fill; ask for what is missing in question instead",
        ),
        (
            {"draft_text": "See [insert link]."},
            "draft_text has a blank for someone to fill; ask for what is missing in question instead",
        ),
        ({"state": "done"}, "a done thread gets no reply draft"),
        ({"state": "action_needed"}, "a action_needed thread gets no reply draft"),
        ({"state": "waiting_for_reply"}, "no nudge is due, so a waiting thread gets no draft"),
        (
            {"draft": "keep"},
            "a reply is owed that needs nothing, and there is no draft: write it",
        ),
        (
            {"draft": "keep", "reply_needs": "their_yes"},
            "a reply is owed that needs their_yes, and there is no draft: write it",
        ),
        (
            {"question": "Shall I say yes?", "reply_needs": "their_yes"},
            "the reply needs their_yes, so there is nothing to ask: leave question empty",
        ),
        (
            {"question": "Which day?", "reply_needs": "their_answer"},
            "a reply is owed that needs their_answer: write no draft, and ask for it in question",
        ),
        (
            {"draft": "keep", "reply_needs": "their_answer"},
            "a reply is owed that needs their_answer: write no draft, and ask for it in question",
        ),
        ({"tell_now": True}, "tell_now is true but message is empty"),
        (
            {"state": "done", "draft": "keep", "tell_now": True, "message": "Called off"},
            "a done thread asks nothing of the user, so tell_now is false",
        ),
        ({"now_true": ""}, "now_true is empty"),
        ({"log": " "}, "log is empty"),
    ],
)
def test_an_answer_that_contradicts_itself_goes_back_with_the_problem_named(
    said: dict[str, object], problem: str
) -> None:
    assert problems_with(_decision(**said), _facts(), signs_as="Sam Keller") == [problem]


@pytest.mark.parametrize(
    ("said", "standing", "nudge_due"),
    [
        ({}, DraftStanding.NONE, False),
        ({"draft_text": "See [1] and the [draft] you sent."}, DraftStanding.NONE, False),
        ({"draft": "keep"}, DraftStanding.OURS, False),
        ({"draft": "keep"}, DraftStanding.THEIRS, False),
        ({"draft": "keep"}, DraftStanding.TURNED_DOWN, False),
        ({"reply_needs": "their_yes"}, DraftStanding.NONE, False),
        (
            {"draft": "keep", "question": "Which day?", "reply_needs": "their_answer"},
            DraftStanding.NONE,
            False,
        ),
        (
            {"state": "action_needed", "draft": "keep", "question": "Which card?"},
            DraftStanding.NONE,
            False,
        ),
        ({"state": "waiting_for_reply"}, DraftStanding.NONE, True),
        ({"state": "done", "draft": "remove"}, DraftStanding.OURS, False),
    ],
)
def test_an_answer_that_holds_is_kept(
    said: dict[str, object], standing: DraftStanding, nudge_due: bool
) -> None:
    facts = _facts(standing=standing, nudge_due=nudge_due)
    assert problems_with(_decision(**said), facts, signs_as="Sam Keller") == []


@pytest.mark.parametrize(
    ("clock", "fit", "problems"),
    [
        ("10:00", "free", []),
        ("09:00", "free", []),
        ("19:00", "not_free", []),
        ("10:00", "not_wanted", []),
        ("20:00", "not_wanted", []),
        (
            "10:00",
            "not_free",
            [
                "Thu 07 Jan, 10:00 is inside a time listed as free, so it is free, and the reply "
                "can take it"
            ],
        ),
        (
            "19:00",
            "free",
            ["Thu 07 Jan, 19:00 is not inside a time listed as free, so it is not_free"],
        ),
    ],
)
def test_a_time_they_offer_is_free_only_when_the_calendar_says_so(
    clock: str, fit: str, problems: list[str]
) -> None:
    said = _decision(times_offered=[{"day": "2027-01-07", "clock": clock, "fit": fit}])
    free = [(_nine(7), _nine(7) + timedelta(hours=10))]
    assert problems_with(said, replace(_facts(), free=free), signs_as="Sam") == problems
    assert problems_with(said, _facts(), signs_as="Sam") == []


_SENT_ON = _view("m1", "Priya <priya@lakeside.in>", body="Ask Office@Lakeside.in for the plan")
_TO_THE_OFFICE = {"write_to": "Office <office@lakeside.in>", "draft_text": "Hello, I rent 4B."}


@pytest.mark.parametrize(
    ("said", "problem"),
    [
        (
            {**_TO_THE_OFFICE, "state": "waiting_for_reply"},
            "the new mail is not sent yet, so this is needs_reply until it is",
        ),
        (
            {**_TO_THE_OFFICE, "state": "done"},
            "the new mail is not sent yet, so this is needs_reply until it is",
        ),
        (
            {**_TO_THE_OFFICE, "write_to": "help@lakeside.in"},
            "write_to is no address you were given (help@lakeside.in): ask for it in question",
        ),
        (
            {**_TO_THE_OFFICE, "write_to": "office"},
            "write_to is no address you were given (office): ask for it in question",
        ),
        (
            {**_TO_THE_OFFICE, "write_to": "Priya@lakeside.in"},
            "priya@lakeside.in is on this thread, so a reply reaches them: leave write_to empty",
        ),
        ({**_TO_THE_OFFICE, "draft_text": ""}, "draft is write but draft_text is empty"),
    ],
)
def test_a_new_mail_goes_only_to_an_address_the_user_was_given_and_is_owed_until_sent(
    said: dict[str, object], problem: str
) -> None:
    assert problems_with(_decision(**said), _facts(_SENT_ON), signs_as="Sam") == [problem]
    assert problems_with(_decision(**_TO_THE_OFFICE), _facts(_SENT_ON), signs_as="Sam") == []


@pytest.mark.parametrize(
    "facts",
    [
        {"notes": "The office is office@lakeside.in"},
        {"about_user": "Their landlord is office@lakeside.in"},
        {"instructions": ("Building questions go to office@lakeside.in",)},
        {"answers": ("Write to office@lakeside.in",)},
    ],
)
def test_the_address_may_come_from_anything_the_user_or_the_notes_say(
    facts: dict[str, Any],
) -> None:
    known = replace(_facts(_view("m1", "priya@lakeside.in")), **facts)
    assert problems_with(_decision(**_TO_THE_OFFICE), known, signs_as="Sam") == []


@pytest.mark.parametrize(
    ("standing", "said", "holds"),
    [
        (DraftStanding.OURS, {"draft": "keep"}, True),
        (DraftStanding.OURS, {"draft": "keep", "state": "waiting_for_reply"}, False),
        (DraftStanding.THEIRS, {"draft": "keep", "state": "done"}, False),
        (DraftStanding.OURS, {"draft": "remove", "state": "done"}, True),
        (DraftStanding.SENT, {"draft": "keep", "state": "done"}, True),
        (DraftStanding.SENT, {"draft": "keep", "state": "waiting_for_reply"}, True),
        # Something is still owed on the thread itself, so it is written.
        (DraftStanding.SENT, {"draft": "keep"}, False),
        (DraftStanding.SENT, {}, True),
    ],
)
def test_a_thread_owes_the_new_mail_until_the_user_has_sent_it(
    standing: DraftStanding, said: dict[str, object], holds: bool
) -> None:
    unsent = _view("d1", "me@acme.dev", labels=["DRAFT"])
    facts = _facts(_SENT_ON, standing=standing, new_mail=[unsent])
    assert (problems_with(_decision(**said), facts, signs_as="Sam") == []) is holds


def test_a_new_mail_is_about_what_the_thread_is_about_and_answers_nobody() -> None:
    for subject in ("Floor plan", "Re: Floor plan", "RE: Fwd: Floor plan"):
        to = new_mail_to(
            "Office <Office@Lakeside.in>", _facts(_view("m1", "p@x.in", subject=subject))
        )
        assert (to.to, to.cc, to.subject) == (("office@lakeside.in",), (), "Floor plan")


_NEW_MAIL = MailThread(
    last_message_id="m2",
    draft=SavedDraft(draft_id="r1", draft_message_id="d1", draft_for="m2", draft_thread_id="t2"),
)


@pytest.mark.parametrize(
    ("kept", "standing", "is_kept"),
    [
        (OURS, DraftStanding.OURS, True),
        (OURS, DraftStanding.TURNED_DOWN, True),
        (OURS, DraftStanding.THEIRS, False),
        (OURS, DraftStanding.NONE, False),
        # Edited, a new mail is still waited for: only its own thread says when it goes out.
        (_NEW_MAIL, DraftStanding.THEIRS, True),
        (_NEW_MAIL, DraftStanding.SENT, False),
        (None, DraftStanding.NONE, False),
    ],
)
def test_gaia_keeps_a_draft_in_mind_while_there_is_something_to_do_about_it(
    kept: MailThread | None, standing: DraftStanding, is_kept: bool
) -> None:
    found = kept_draft(_facts(_SENT_ON, kept=kept, standing=standing))
    assert found == (kept.draft if kept is not None and is_kept else None)


def test_a_question_that_is_still_open_need_not_be_asked_again() -> None:
    said = _decision(draft="keep", reply_needs="their_answer")
    assert problems_with(said, replace(_facts(), open_question="Which day?"), signs_as=None) == []


#: The newest message is the user's own, and it promised something for a later day.
PROMISED = replace(_facts(), newest=_newest(own=True))


@pytest.mark.parametrize(
    "said",
    [
        {"draft_text": "I will send the numbers on Friday."},
        {"draft": "keep", "question": "Are the numbers ready?", "reply_needs": "their_answer"},
    ],
)
def test_a_user_who_wrote_last_is_neither_drafted_for_nor_asked(said: dict[str, object]) -> None:
    """Regression: a promise the user had just sent was drafted to the same person again."""
    assert problems_with(_decision(**said), PROMISED, signs_as="Me") == [
        "the user wrote last, so nobody waits for a reply from you to write or ask about: keep or "
        "remove the draft, and leave question empty"
    ]


@pytest.mark.parametrize("reply_needs", ["nothing", "their_answer"])
def test_what_the_user_promised_is_owed_with_no_draft(reply_needs: str) -> None:
    said = _decision(draft="keep", reply_needs=reply_needs)
    assert problems_with(said, PROMISED, signs_as="Me") == []


@pytest.mark.parametrize(
    "why", [{"nudge_due": True}, {"answers": ("It is ready",)}, {"was_asked_for": True}]
)
def test_there_may_be_something_new_to_say_after_the_users_own_message(
    why: dict[str, object],
) -> None:
    assert problems_with(_decision(), replace(PROMISED, **why), signs_as="Me") == []


@pytest.mark.parametrize(
    ("draft_text", "holds"),
    [
        ("Hi Ana,\n\nHere is what you asked for:\n\nSam", False),
        ("Hola Ana:\n\nAquí tienes lo que pediste:\n\nUn saludo,\nSam Keller", False),
        ("Hi Ana,\n\nHere is what you asked for:", False),
        ("Dear Ana:\n\nThe hall is free.\n\nSam", True),
        ("Two dates work:\n- 9 March\nSam", True),
        ("The total is 480 euros: 12 seats at 40.\nSam", True),
    ],
)
def test_a_draft_never_announces_what_is_not_there(draft_text: str, holds: bool) -> None:
    found = problems_with(_decision(draft_text=draft_text), _facts(), signs_as="Sam Keller")
    assert found == (
        []
        if holds
        else ["draft_text announces something and then ends: put it in, or write no draft"]
    )


def test_a_draft_that_says_a_file_is_with_it_goes_back() -> None:
    said = _decision(draft_text="The plan is attached.", announced_but_missing="the plan, attached")
    assert problems_with(said, _facts(), signs_as="Sam") == [
        "draft_text announces what is not in it (the plan, attached): write only what is there, or "
        "ask the user for the rest"
    ]
    unwritten = _decision(draft="keep", state="done", announced_but_missing="the plan")
    assert problems_with(unwritten, _facts(), signs_as="Sam") == []


@pytest.mark.parametrize("why", [{"answers": ("The second floor",)}, {"was_asked_for": True}])
def test_a_done_thread_is_told_to_a_user_who_answered_or_asked(why: dict[str, object]) -> None:
    said = _decision(state="done", draft="keep", tell_now=True, message="All settled")
    assert problems_with(said, replace(_facts(), **why), signs_as=None) == []


def test_the_thread_is_written_out_saying_whose_each_message_is() -> None:
    named = {"filename": "plan.pdf", "mimeType": None, "size": 1, "attachmentId": None}
    unnamed = {**named, "filename": None}
    facts = _facts(
        _view("m1", "priya@lakeside.in", cc="al@y.co", attachments=[named, unnamed]),
        _view("m2", "me@acme.dev", labels=["SENT"], body="On it"),
        _view("d1", "me@acme.dev", labels=["DRAFT", "SENT"], body=None, snippet="Unsent"),
    )
    assert written_out(facts.messages) == (
        "From: priya@lakeside.in\nTo: Me <me@acme.dev>\nCc: al@y.co\nDate: Wed, 6 Jan 2027\n"
        "Subject: Floor plan\nAttachments: plan.pdf, unnamed\n\nHi\n\n"
        "From: me@acme.dev (sent by the user)\nTo: Me <me@acme.dev>\nDate: Wed, 6 Jan 2027\n"
        "Subject: Floor plan\n\nOn it\n\n"
        "From: me@acme.dev (the user's unsent DRAFT)\nTo: Me <me@acme.dev>\n"
        "Date: Wed, 6 Jan 2027\nSubject: Floor plan\n\nUnsent"
    )


def test_free_times_read_a_line_a_day_and_an_unread_calendar_offers_none() -> None:
    thursday = datetime(2027, 1, 7, 9, 0, tzinfo=ZONE)
    free = [
        (thursday, thursday + timedelta(hours=1)),
        (thursday + timedelta(hours=3), thursday + timedelta(hours=10)),
        (thursday + DAY, thursday + DAY + timedelta(minutes=30)),
    ]
    assert written_times(free) == (
        "Thu 07 Jan: free 09:00-10:00, 12:00-19:00\nFri 08 Jan: free 09:00-09:30"
    )
    assert written_times(None) == (
        "Their calendar cannot be read. When a reply turns on a time, ask them whether it suits."
    )
    assert written_times([]) == "None in the days ahead."


def test_the_change_to_a_draft_is_one_of_three_words() -> None:
    assert {change.value for change in DraftChange} == {"keep", "write", "remove"}
