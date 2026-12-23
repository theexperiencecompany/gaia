"""What code holds the desk's answers to, and what it writes itself."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date

from pydantic import ValidationError
import pytest

from app.constants.desk_buckets import DeskBucket
from app.constants.task_work import (
    DESK_FYI_MAX_LINES,
    DESK_LINE_MAX_WORDS,
    DESK_SUGGEST_AFTER_DAYS,
    InboxDeskAsk,
)
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.inbox_desk_models import (
    DeskReport,
    ListItem,
    MailKind,
    MailSender,
    SenderNote,
    SortedMail,
    SortedThread,
)
from app.models.task_models import DeskProgress
from app.services.canvas_markdown import starting_canvas
from app.services.tasks.jobs.inbox_desk.acting import report_lines, should_ask_about_list
from app.services.tasks.jobs.inbox_desk.deciding import (
    DeskDecision,
    Sorted,
    followable,
    report_problems,
    sender_to_suggest,
    senders_to_conclude,
    sorting_problems,
)
from app.services.tasks.jobs.inbox_desk.judging import Judged
from app.services.tasks.jobs.inbox_desk.reading import (
    DeskAccount,
    DeskFacts,
    DeskThread,
    _by_thread,
    rules_in,
)

pytestmark = pytest.mark.unit

TODAY = date(2027, 1, 6)
LONG = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"


def _said(n: int = 1, **said: object) -> SortedThread:
    plain = {"kind": "fyi", "title": "", "act_by": None, "finding": "", "work": ""}
    return SortedThread.model_validate({**plain, "n": n, **said})


@pytest.mark.parametrize(
    ("threads", "problem"),
    [
        ([_said(1)], "thread 2 has no answer"),
        ([_said(2)], "thread 1 has no answer"),
        ([_said(1), _said(2), _said(3)], "there is no thread 3"),
        ([_said(1), _said(2), _said(2)], "thread 2 is answered more than once"),
        ([_said(1), _said(2, kind="reply")], "thread 2 has no title"),
        ([_said(1), _said(2, finding=LONG)], "thread 2: finding is over"),
        ([_said(1), _said(2, work="Add it")], "no app is connected"),
    ],
)
def test_a_sorting_that_does_not_hold_goes_back(threads: list[SortedThread], problem: str) -> None:
    (found,) = sorting_problems(SortedMail(threads=threads), 2, has_apps=False)
    assert problem in found


def test_a_sorting_of_every_thread_once_is_kept() -> None:
    full = " ".join(["word"] * DESK_LINE_MAX_WORDS)
    threads = [
        _said(2, work="Add the flight", finding=full),
        _said(1, kind="act", title="Bank · card"),
    ]
    assert sorting_problems(SortedMail(threads=threads), 2, has_apps=True) == []


def _report(**said: object) -> DeskReport:
    plain = {"fyi": [], "senders": [], "suggestion": "", "list_items": [], "rules_left": []}
    return DeskReport.model_validate({**plain, **said})


NOTE = SenderNote(address="n@github.com", treatment="count only", line="GitHub is low priority")


@pytest.mark.parametrize(
    ("report", "problem"),
    [
        (_report(fyi=[LONG]), "is over"),
        (_report(fyi=["a line"] * (DESK_FYI_MAX_LINES + 1)), "fyi has more than"),
        (_report(senders=[NOTE]), "n@github.com is not one of the senders"),
        (_report(rules_left=["Count it"]), "is not one of the rules, word for word"),
        (_report(list_items=[ListItem(title="Pay", due=None)]), "no rule asks for list_items"),
    ],
)
def test_a_report_that_does_not_hold_goes_back(report: DeskReport, problem: str) -> None:
    (found,) = report_problems(report, [], [])
    assert problem in found


def test_things_for_their_list_are_refused_in_plain_words_when_no_rule_wants_them() -> None:
    report = _report(list_items=[ListItem(title="Pay", due=None)])
    assert report_problems(report, [], []) == ["no rule asks for list_items"]


def test_a_report_that_holds_is_kept() -> None:
    report = _report(
        fyi=["a line"] * DESK_FYI_MAX_LINES,
        senders=[NOTE],
        rules_left=["Count it"],
        list_items=[ListItem(title="Pay", due=TODAY)],
    )
    assert report_problems(report, ["n@github.com"], ["Count it"]) == []


def _sender(address: str, **said: object) -> MailSender:
    plain = {"first_seen": date(2026, 12, 1), "last_seen": TODAY, "days": 9, "mails": 50}
    return MailSender.model_validate(
        {
            "user_id": "u1",
            "address": address,
            "treatment": "count only",
            **plain,
            **said,
        }
    )


def test_a_change_is_offered_for_the_busiest_sender_the_desk_is_sure_of() -> None:
    senders = [
        _sender("quiet@x.co", mails=20),
        _sender("busy@x.co", mails=90),
        _sender("new@x.co", mails=500, days=6),
        _sender("offered@x.co", mails=500, suggested_on=TODAY),
        _sender("gone@x.co", mails=500, last_seen=date(2027, 1, 4)),
        _sender("unsure@x.co", mails=500, treatment=None),
    ]
    assert sender_to_suggest({each.address: each for each in senders}, TODAY) == "busy@x.co"
    assert sender_to_suggest({}, TODAY) is None
    # Just enough days, last heard from yesterday.
    just = _sender("just@x.co", days=DESK_SUGGEST_AFTER_DAYS, last_seen=date(2027, 1, 5))
    assert sender_to_suggest({"just@x.co": just}, TODAY) == "just@x.co"


def test_a_sender_is_never_seen_last_before_first() -> None:
    with pytest.raises(
        ValidationError, match=r"Value error, a sender cannot be seen last before they were seen"
    ):
        _sender("odd@x.co", first_seen=TODAY, last_seen=date(2027, 1, 5))


def test_a_conclusion_waits_for_days_of_evidence_and_is_drawn_once() -> None:
    wrote = replace(ACCOUNT, counts=Counter({"new@x.co": 9, "due@x.co": 1, "known@x.co": 5}))
    unsure = {"treatment": None}
    senders = [
        _sender("due@x.co", days=3, **unsure),
        _sender("early@x.co", days=2, **unsure),
        _sender("away@x.co", days=9, **unsure),
        _sender("known@x.co", days=9),
    ]
    facts = replace(_facts(), accounts=[wrote], senders={each.address: each for each in senders})
    assert senders_to_conclude(facts) == ["due@x.co"]


@pytest.mark.parametrize(
    ("said", "bucket", "kind"),
    [
        ({"kind": "act"}, None, MailKind.FYI),
        ({"kind": "act"}, DeskBucket.ACT, MailKind.ACT),
        ({"kind": "act", "act_by": TODAY}, None, MailKind.ACT),
        ({"kind": "reply"}, None, MailKind.REPLY),
    ],
)
def test_something_to_do_with_no_day_to_do_it_by_is_a_mention_not_a_task(
    said: dict[str, object], bucket: DeskBucket | None, kind: MailKind
) -> None:
    """Regression: one bank account added in Stripe became five tasks on a recorded morning."""
    sorted_ = Sorted(ACCOUNT, DeskThread("t1", "", bucket), _said(1, title="Stripe", **said))
    assert followable(sorted_).said.kind is kind


def _view(id_: str, thread: str, *labels: str) -> GmailMessageView:
    return GmailMessageView(
        id=id_,
        thread_id=thread,
        sender="a@b.co",
        from_address="a@b.co",
        to="",
        subject="",
        snippet="",
        time="",
        is_read=True,
        attachments=[],
        labels=list(labels),
        cc="",
        bcc="",
    )


def test_a_thread_is_what_its_most_pressing_message_is_and_says_where_it_is() -> None:
    newest_first = [
        Judged(_view("m4", "t1", "CATEGORY_FORUMS", "CATEGORY_UPDATES"), DeskBucket.JUNK),
        Judged(_view("m3", "t2"), DeskBucket.FYI),
        Judged(_view("m2", "t1"), None),
        Judged(_view("m1", "t2"), DeskBucket.ACT),
    ]
    first, second = _by_thread(newest_first, "work")
    assert (first.id, first.bucket, first.where) == ("t1", None, "work, Updates")
    assert (second.id, second.bucket, second.where) == ("t2", DeskBucket.ACT, "work")
    assert [each.id for each in second.messages] == ["m1", "m3"]


def test_the_users_rules_are_read_one_a_line_without_the_canvas_words() -> None:
    rules = ["Never bring up Ahrefs", "Xero invoices are for my accountant"]
    assert rules_in(starting_canvas("Inbox desk", rules)) == rules
    assert rules_in(starting_canvas("Inbox desk")) == []
    assert rules_in(None) == []
    # As a person writes them.
    assert rules_in("## Standing rules\n-Xero first\nXero second\n") == [
        "Xero first",
        "Xero second",
    ]


ACCOUNT = DeskAccount("acc_1", "work", [], [], Counter(), {})


def _facts(*unread: str, asked: bool = False) -> DeskFacts:
    progress = DeskProgress(asked={InboxDeskAsk.TODOS: TODAY} if asked else {})
    return DeskFacts([ACCOUNT], list(unread), [], {}, [], progress)


def _decision(
    *said: SortedThread, report: DeskReport | None = None, suggested: str | None = None
) -> DeskDecision:
    thread = DeskThread("t1", "work, Forums")
    return DeskDecision(
        [Sorted(ACCOUNT, thread, each) for each in said], report or _report(), suggested
    )


def test_the_lines_go_from_what_is_theirs_to_do_to_what_gaia_noticed() -> None:
    decision = _decision(
        _said(1, finding="Flight to Goa · Fri"),
        _said(2, finding=" "),
        report=_report(
            fyi=["1 receipt · Shop"], senders=[NOTE], suggestion="Archive it? Reply yes or no."
        ),
        suggested="n@github.com",
    )
    assert report_lines(_facts("home"), decision) == [
        "home could not be read this morning; it is tried again tomorrow",
        "Flight to Goa · Fri · work, Forums",
        "1 receipt · Shop",
        "GitHub is low priority; reply to change",
        "Archive it? Reply yes or no.",
    ]


@pytest.mark.parametrize(
    ("kind", "asked", "suggested", "asks"),
    [
        (MailKind.ACT, False, None, True),
        (MailKind.ACT, True, None, False),
        # One yes-or-no question a morning, so a bare yes can mean only one thing.
        (MailKind.ACT, False, "n@github.com", False),
        (MailKind.REPLY, False, None, False),
    ],
)
def test_the_list_question_is_asked_once_ever_and_never_beside_another(
    kind: MailKind, asked: bool, suggested: str | None, asks: bool
) -> None:
    decision = _decision(_said(kind=kind), suggested=suggested)
    assert should_ask_about_list(_facts(asked=asked), decision, ["a line"]) is asks
    assert should_ask_about_list(_facts(asked=asked), decision, []) is False
