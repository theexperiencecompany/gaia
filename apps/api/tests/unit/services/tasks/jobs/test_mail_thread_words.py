"""The words a thread's ask is shown in: short, and nothing in them that nobody said."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.models.mail_thread_models import MailDecision, MailThread, SavedDraft
from app.models.task_ask_models import AskFact, AskMail
from app.services.calendar_events import Span
from app.services.tasks.jobs.mail_thread.deciding import problems_with
from app.services.tasks.jobs.mail_thread.drafts import draft_as_read
from app.services.tasks.jobs.mail_thread.facts import MailFacts
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from app.services.tasks.jobs.mail_thread.wording import choices_of, mail_that_came_in, proven_facts
from tests.unit.services.tasks.jobs.test_mail_thread_rules import _decision, _facts, _view

pytestmark = pytest.mark.unit

DANA = _view(
    "m1",
    "Dana Whitlock <dana@northwind.io>",
    from_address="dana@northwind.io",
    body="The total for the year is $84,960.\nPay yearly and we take\n7% off.",
    time="Mon, 4 Jan 2027 10:12:00 +0000",
)
OWN = _view(
    "m2",
    "Me <me@acme.dev>",
    body="We’d pay  “yearly”",
    labels=["SENT"],
    time="Tue, 5 Jan 2027 08:00:00 +0530",
)
DRAFTED = MailThread(
    last_message_id="m1",
    draft=SavedDraft(draft_id="r1", draft_message_id="d1", draft_for="m1"),
)
PRICE = {"text": "$84,960", "said": "The total for the year is $84,960."}
LESS = {"text": "$79,012", "said": "Pay yearly and we take 7% off"}
ASKS = {
    "happened": "Dana wants $84,960 for the contract.",
    "send_question": "Ask for $79,012?",
    "draft_text": "Hi Dana, could you do $79,012 if we pay yearly?",
}


def _priced(**said: object) -> MailDecision:
    return _decision(**{**ASKS, "facts": [PRICE, LESS], **said})


def _problems(decision: MailDecision, facts: MailFacts | None = None) -> list[str]:
    return problems_with(decision, facts or _facts(DANA), signs_as="Sam")


def test_an_ask_whose_every_amount_was_said_or_accounted_for_holds() -> None:
    assert _problems(_priced()) == []


@pytest.mark.parametrize(
    ("said", "problem"),
    [
        (
            {"happened": " "},
            "something waits for the user, so say in happened what happened",
        ),
        ({"happened": "Shall I ask Dana?"}, "happened says what happened and asks nothing"),
        ({"happened": "D" * 111}, "happened is 111 characters: say it in 110"),
        (
            {"send_question": " "},
            "a draft of yours waits, so say in send_question what sending it comes to",
        ),
        ({"send_question": "y" * 71}, "send_question is 71 characters: ask it in 70"),
        ({"because": "b" * 141}, "because is 141 characters: say it in 140"),
        (
            {"because": "You paid $72,000 last year."},
            "nothing you were given says $72,000: leave it out, or give the words it was worked "
            "out from in facts, copied letter for letter",
        ),
        (
            {"facts": [PRICE, {"text": "$79,012", "said": "Yearly you save 7%"}]},
            "nothing you were given says $79,012: leave it out, or give the words it was worked "
            "out from in facts, copied letter for letter",
        ),
        (
            {"facts": [PRICE]},
            "nothing you were given says $79,012: leave it out, or give the words it was worked "
            "out from in facts, copied letter for letter",
        ),
        (
            {"happened": "Dana wants $84,690, or 8% off.", "facts": [PRICE, LESS]},
            "nothing you were given says $84,690, 8%: leave it out, or give the words it was "
            "worked out from in facts, copied letter for letter",
        ),
    ],
)
def test_an_ask_that_does_not_hold_goes_back_with_the_problem_named(
    said: dict[str, object], problem: str
) -> None:
    assert _problems(_priced(**said)) == [problem]


def test_a_line_as_long_as_it_may_be_holds() -> None:
    longest = _priced(
        happened="D" * 110,
        send_question="$84,960" + "y" * 63,
        because="b" * 140,
        their_words="w" * 120,
    )
    assert _problems(longest) == []


def test_a_question_too_says_what_happened() -> None:
    asked = _decision(
        draft="keep", reply_needs="their_answer", happened="", send_question="", question="Which?"
    )
    assert _problems(asked) == ["something waits for the user, so say in happened what happened"]


@pytest.mark.parametrize("said", ['"We can do Friday."', "we can do friday", "‘We can do Friday’"])
def test_words_count_as_theirs_however_a_mail_program_quotes_or_breaks_them(said: str) -> None:
    quoted = _view("m1", "Dana <dana@northwind.io>", body="Fine:\n> We can\n> do Friday, or later")
    (found,) = proven_facts(
        _decision(happened="Dana can do Friday.", facts=[{"text": "Friday", "said": said}]),
        _facts(quoted),
        mail="",
    )
    assert found.said_by == "Dana"


@pytest.mark.parametrize(("length", "holds"), [(200, True), (201, False)])
def test_a_question_is_short_enough_to_read_in_a_list(length: int, holds: bool) -> None:
    asked = _decision(
        draft="keep", reply_needs="their_answer", send_question="", question="q" * length
    )
    assert _problems(asked) == ([] if holds else ["question is 201 characters: ask it in 200"])


@pytest.mark.parametrize(
    ("said", "standing"),
    [
        ({"state": "done", "draft": "keep"}, DraftStanding.NONE),
        ({"state": "done", "draft": "remove"}, DraftStanding.OURS),
        ({"state": "action_needed", "draft": "keep"}, DraftStanding.NONE),
        ({"state": "action_needed", "draft": "keep"}, DraftStanding.OURS),
        ({"draft": "keep"}, DraftStanding.THEIRS),
    ],
)
def test_a_thread_that_waits_for_nothing_of_the_users_needs_no_words(
    said: dict[str, object], standing: DraftStanding
) -> None:
    silent = _decision(happened="", send_question="", **said)
    assert _problems(silent, _facts(DANA, standing=standing, kept=DRAFTED)) == []


def test_a_draft_that_still_fits_needs_its_words_again() -> None:
    kept = _decision(draft="keep", happened="", send_question="")
    assert _problems(kept, _facts(DANA, standing=DraftStanding.OURS, kept=DRAFTED)) == [
        "something waits for the user, so say in happened what happened",
        "a draft of yours waits, so say in send_question what sending it comes to",
    ]


@pytest.mark.parametrize(
    "written",
    ["$84960", "$84,960.00", "84 960 €", "84.960,00 €", "USD 84,960"],
)
def test_an_amount_counts_as_said_however_it_was_written(written: str) -> None:
    said = _view("m1", "dana@northwind.io", body=f"It is {written} a year")
    line = {"happened": "Dana wants $84,960.", "send_question": "Say yes?", "facts": []}
    problems = _problems(_decision(**line), _facts(said))
    # A space inside a number is how some write thousands, and is no other number.
    assert problems == []


@pytest.mark.parametrize("fact", ["480 euros per month", "$480", "480"])
def test_a_worked_out_amount_counts_however_its_fact_writes_it(fact: str) -> None:
    offer = _view("m1", "me@acme.dev", body="12 seats at 40 euros per seat", labels=["SENT"])
    said = _decision(
        happened="Marco asks for the monthly total.",
        send_question="Confirm €480 a month?",
        facts=[{"text": fact, "said": "12 seats at 40 euros per seat"}],
    )
    assert _problems(said, _facts(offer)) == []


@pytest.mark.parametrize(
    "known",
    [
        {"answers": ("Go up to $500",)},
        {"instructions": ("Never above $500",)},
        {"notes": "Agreed on $500"},
        {"about_user": "Budget is $500"},
    ],
)
def test_what_gaia_knows_of_the_user_proves_an_amount_too(known: dict[str, object]) -> None:
    facts = replace(_facts(DANA), **known)
    said = _decision(happened="Dana asked for a price.", send_question="Offer $500?")
    assert _problems(said, facts) == []
    ((words, *_),) = [value if isinstance(value, tuple) else (value,) for value in known.values()]
    proven = _decision(send_question="Offer $500?", facts=[{"text": "$500", "said": words}])
    assert proven_facts(proven, facts, mail="") == [AskFact(text="$500", said=str(words))]


def test_a_fact_says_who_wrote_it_and_when() -> None:
    said = _priced(facts=[PRICE, {"text": "Yearly", "said": 'We\'d pay "yearly"'}])
    assert proven_facts(said, _facts(DANA, OWN), mail=said.draft_text) == [
        AskFact(
            text="$84,960",
            said="The total for the year is $84,960.",
            said_by="Dana Whitlock",
            said_at=datetime(2027, 1, 4, 10, 12, tzinfo=UTC),
        ),
        AskFact(
            text="Yearly",
            said='We\'d pay "yearly"',
            said_by="Me",
            is_own=True,
            said_at=datetime(2027, 1, 5, 2, 30, tzinfo=UTC),
        ),
    ]


def test_a_fact_that_stands_nowhere_the_user_reads_is_left_out() -> None:
    said = _priced(facts=[LESS, {"text": "$1,000", "said": "The total for the year is $84,960."}])
    assert [fact.text for fact in proven_facts(said, _facts(DANA), mail="")] == ["$79,012"]


def test_an_ask_shows_the_mail_it_is_about_by_its_own_words() -> None:
    said = _priced(their_words="pay yearly and we take 7% off")
    assert _problems(said, _facts(DANA, OWN)) == []
    assert mail_that_came_in(said, _facts(DANA, OWN)) == AskMail(
        from_name="Dana Whitlock",
        from_address="dana@northwind.io",
        said="pay yearly and we take 7% off",
        body="The total for the year is $84,960.\nPay yearly and we take\n7% off.",
        at=datetime(2027, 1, 4, 10, 12, tzinfo=UTC),
    )
    assert mail_that_came_in(_priced(), _facts(DANA)) is None


def test_words_nobody_wrote_show_no_mail_and_cost_the_thread_nothing() -> None:
    said = _priced(their_words="Can you sign today?")
    assert _problems(said) == []
    assert mail_that_came_in(said, _facts(DANA)) is None


def test_a_draft_the_user_answered_past_needs_no_words() -> None:
    """They wrote themselves and left GAIA's draft lying there; code takes it away."""
    kept = _decision(state="waiting_for_reply", draft="keep", happened="", send_question="")
    answered = _facts(DANA, OWN, newest_is_own=True, standing=DraftStanding.OURS, kept=DRAFTED)
    assert _problems(kept, answered) == []


def test_the_users_own_mail_is_never_shown_as_what_came_in() -> None:
    said = _priced(their_words="We'd pay")
    assert mail_that_came_in(said, _facts(DANA, OWN)) is None


def test_their_words_are_a_few() -> None:
    long = _view("m1", "dana@northwind.io", body=f"$84,960 $79,012 {'w' * 121}")
    said = _priced(facts=[], their_words="w" * 121)
    assert _problems(said, _facts(long)) == ["their_words is 121 characters: copy 120 at most"]


def test_the_newest_mail_that_says_it_is_the_source() -> None:
    again = _view("m3", "Raj <raj@northwind.io>", body=DANA.body, time="nonsense")
    (found,) = proven_facts(_priced(facts=[PRICE]), _facts(DANA, again), mail="")
    assert (found.said_by, found.said_at) == ("Raj", None)


def test_gaias_own_draft_proves_nothing() -> None:
    draft = _view("d1", "me@acme.dev", body="We can pay $500", labels=["DRAFT"])
    said = _priced(
        send_question="Ask for less?", facts=[{"text": "$500", "said": "We can pay $500"}]
    )
    assert proven_facts(said, _facts(DANA, draft), mail="We can pay $500") == []


@pytest.mark.parametrize("misquoted", ["It comes to $84,960", " "])
def test_a_misquoted_fact_is_not_shown_and_costs_the_thread_nothing(misquoted: str) -> None:
    said = _priced(facts=[LESS, {"text": "$84,960", "said": misquoted}])
    assert _problems(said) == []
    assert [fact.text for fact in proven_facts(said, _facts(DANA), mail="")] == ["$79,012"]


def test_a_time_they_are_free_is_a_fact_of_their_calendar() -> None:
    free = [(datetime(2027, 1, 7, 15, tzinfo=UTC), datetime(2027, 1, 7, 17, tzinfo=UTC))]
    said = _priced(
        happened="Maya can do Thursday at 3.",
        facts=[{"text": "Thursday at 3", "said": "Thu 07 Jan: free 15:00-17:00"}],
    )
    assert proven_facts(said, replace(_facts(DANA), free=free), mail="") == [
        AskFact(text="Thursday at 3", said="Thu 07 Jan: free 15:00-17:00", said_by="Your calendar")
    ]


@pytest.mark.parametrize("free", [None, []])
def test_a_calendar_that_shows_no_free_time_proves_nothing(free: list[Span] | None) -> None:
    said = _priced(
        happened="Maya has none in the days ahead.",
        facts=[{"text": "none", "said": "None in the days ahead."}],
    )
    assert proven_facts(said, replace(_facts(DANA), free=free), mail="") == []


def test_a_file_named_on_a_mail_can_prove_a_fact() -> None:
    file = {"filename": "Quote 2027.pdf", "mimeType": None, "size": 1, "attachmentId": None}
    sent = _view("m1", "dana@northwind.io", attachments=[file])
    said = _decision(
        happened="Dana sent the 2027 quote.",
        facts=[{"text": "2027 quote", "said": "Quote 2027.pdf"}],
    )
    (found,) = proven_facts(said, _facts(sent), mail="")
    assert (found.said, found.said_by) == ("Quote 2027.pdf", "dana@northwind.io")


@pytest.mark.parametrize(
    ("named", "called"),
    [
        ("Dana Whitlock <dana@northwind.io>", "Dana"),
        ("Dr. Maximiliane von Berg <dana@northwind.io>", "Maximiliane"),
        ('"Whitlock, Dana" <dana@northwind.io>', "Dana"),
        ("M. <dana@northwind.io>", "M."),
        ('"Sarah Chen, PhD" <dana@northwind.io>', "Sarah"),
        ('"Whitlock, Dana, M.D." <dana@northwind.io>', "Dana"),
        ('"Northwind, Inc." <dana@northwind.io>', "Northwind"),
        ('"Keller, Brown, Ito" <dana@northwind.io>', "Keller, Brown, Ito"),
        ('"dana@acme.dev on Slack" <dana@northwind.io>', "dana@acme.dev on Slack"),
        ("dana@northwind.io", "dana@northwind.io"),
    ],
)
def test_a_draft_on_the_thread_names_who_it_goes_to_as_people_do(named: str, called: str) -> None:
    draft = _view(
        "d1", "me@acme.dev", to="dana@northwind.io", cc="al@y.co", body=" Hi ", labels=["DRAFT"]
    )
    read = draft_as_read(_facts(_view("m1", named), draft))
    assert read is not None
    assert (read.call_name, read.to, read.cc, read.body) == (
        called,
        ["dana@northwind.io"],
        ["al@y.co"],
        "Hi",
    )
    assert draft_as_read(_facts(_view("m1", named))) is None


@pytest.mark.parametrize(
    ("offered", "shown"),
    [
        (["Thursday at 3", " Friday at 11 "], ["Thursday at 3", "Friday at 11"]),
        (["Yes", "No", "Yes", ""], ["Yes", "No"]),
        (["a", "b", "c", "d"], ["a", "b", "c", "d"]),
        ([], []),
        (["Yes"], []),
        (["a", "b", "c", "d", "e"], []),
        (["a" * 40, "b"], ["a" * 40, "b"]),
        (["a" * 41, "b"], []),
    ],
)
def test_a_question_offers_a_few_short_answers_or_none(
    offered: list[str], shown: list[str]
) -> None:
    assert choices_of(_decision(choices=offered)) == shown
