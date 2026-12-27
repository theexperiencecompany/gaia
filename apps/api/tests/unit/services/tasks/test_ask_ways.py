"""The buttons an ask comes with, and what words are for on it, the same wherever it is shown."""

from datetime import UTC, datetime, timedelta
import json
import os
from zoneinfo import ZoneInfo

import pytest

from app.constants.tasks import AskGroup, MailFate, TaskNeed
from app.models.hil_models import ApprovalDetail
from app.models.task_ask_models import (
    AskAction,
    AskButton,
    AskCost,
    AskDraft,
    AskOption,
    AskSentMail,
    AskWays,
    ButtonNeeds,
    ButtonOpens,
    LinkAnswer,
)
from app.models.task_models import AskElsewhere
from app.schemas.tasks import TaskAskResponse
from app.services.tasks.ask_ways import times_from, ways_of as all_ways_of
from tests.helpers import REPO_ROOT

pytestmark = pytest.mark.unit

#: A Wednesday.
NOON = datetime(2027, 1, 6, 12, tzinfo=ZoneInfo("Asia/Kolkata"))
DRAFT = AskDraft(to_name="Dana Whitlock", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")


def _ask(kind: TaskNeed, **said: object) -> TaskAskResponse:
    asked = {"kind": kind, "group": AskGroup.DECIDE, "id": "a", "prompt": "Well?", "choices": []}
    return TaskAskResponse.model_validate({**asked, **said})


def ways_of(ask: TaskAskResponse, *, is_repeating: bool) -> AskWays:
    return all_ways_of(ask, is_repeating=is_repeating, times=times_from(NOON))


def _mail(id_: str) -> AskAction:
    written = [ApprovalDetail(label="Message", value="Hi", written="Hi")]
    return AskAction(id=id_, headline=f"Email {id_}", to=f"{id_}@x.co", details=written)


def _lost(name: str | None, fate: MailFate = MailFate.REFUSED) -> AskSentMail:
    return AskSentMail(
        id=f"{name}-1",
        name=name,
        to="old@x.co",
        fate=fate,
        sent_at=datetime(2027, 1, 4, tzinfo=UTC),
        trouble=None,
    )


BOOK = AskAction(id="b", headline="Book the table")


def _says(button: AskButton) -> tuple[object, ...]:
    return button.label, button.label_chosen, button.label_until, button.answer


@pytest.mark.parametrize(
    ("actions", "yes", "no"),
    [
        (
            [_mail("ana")],
            ("Send it", None, None, LinkAnswer.YES),
            ("Don't send", None, None, LinkAnswer.NO),
        ),
        (
            [_mail("ana"), _mail("ben")],
            ("Send all 2", "Send {chosen}", "Tick what to send", LinkAnswer.YES),
            ("Don't send", "Don't send {chosen}", None, LinkAnswer.NO),
        ),
        ([BOOK], ("Yes", None, None, LinkAnswer.YES), ("No", None, None, LinkAnswer.NO)),
        (
            # One that sends nothing makes it a yes to things, not a send.
            [_mail("ana"), BOOK],
            ("Yes to all 2", "Yes to {chosen}", "Tick what to do", LinkAnswer.YES),
            ("No to all 2", "No to {chosen}", None, LinkAnswer.NO),
        ),
    ],
)
def test_a_yes_and_a_no_are_worded_by_what_they_do(
    actions: list[AskAction], yes: tuple[object, ...], no: tuple[object, ...]
) -> None:
    ways = ways_of(_ask(TaskNeed.APPROVAL, actions=actions), is_repeating=False)
    assert [_says(each) for each in ways.buttons] == [yes, no]
    assert [each.is_main for each in ways.buttons] == [True, False]
    needs = ButtonNeeds.TICKS if len(actions) > 1 else None
    assert {each.needs for each in ways.buttons} == {needs}
    assert all(each.is_undoable for each in ways.buttons)
    assert ways.field is not None and ways.field.label == "Ask or change something"


def test_sending_a_mail_again_says_where_it_goes_and_who_is_left_out() -> None:
    one = _ask(TaskNeed.APPROVAL, actions=[_mail("jonas")], mails=[_lost("Jonas")])
    yes, no = ways_of(one, is_repeating=False).buttons
    assert (yes.label, yes.short) == ("Send to jonas@x.co", "Send again")
    assert no.label == "Leave Jonas out"
    two = _ask(
        TaskNeed.APPROVAL,
        actions=[_mail("ana"), _mail("ben")],
        mails=[_lost("Ana"), _lost("Ben"), _lost("Cleo", MailFate.WENT_OUT)],
    )
    assert [each.label for each in ways_of(two, is_repeating=False).buttons] == [
        "Send all 2",
        "Leave them out",
    ]


def test_a_mail_is_sent_or_left_for_later() -> None:
    ways = ways_of(_ask(TaskNeed.DRAFT, draft=DRAFT), is_repeating=False)
    [send] = ways.buttons
    assert (send.label, send.said, send.is_undoable) == ("Send to Dana", "Sending to Dana", True)
    assert [each.label for each in ways.later] == ["Tonight", "Tomorrow", "Monday"]


@pytest.mark.parametrize("choices", [["Yes", "No"], ["no", "yes"]])
def test_a_yes_or_no_question_has_a_button_for_each(choices: list[str]) -> None:
    yes, no = ways_of(_ask(TaskNeed.QUESTION, choices=choices), is_repeating=False).buttons
    assert (yes.is_main, no.is_main) == (True, False)
    assert [(each.words or "").lower() for each in (yes, no)] == ["yes", "no"]
    assert {yes.words, no.words} == set(choices)


def test_a_question_takes_a_pick_when_there_is_one_and_always_words() -> None:
    picks = ways_of(
        _ask(TaskNeed.QUESTION, options=[AskOption(name="Riverside")], happened="Two are free."),
        is_repeating=False,
    )
    [pick] = picks.buttons
    assert (pick.needs, pick.label_until, pick.label_chosen, pick.answer) == (
        ButtonNeeds.PICK,
        "Choose one",
        "Answer: {chosen}",
        LinkAnswer.SAY,
    )
    assert picks.field is not None and picks.field.label == "Or answer in your own words"
    open_ended = ways_of(_ask(TaskNeed.QUESTION), is_repeating=False)
    assert open_ended.buttons == []
    assert open_ended.field is not None and open_ended.field.label == "Answer in your own words"


@pytest.mark.parametrize(
    ("choices", "is_repeating", "labels"),
    [
        (["Yes", "No"], False, ["Choose one", "Ask me again", "Drop it"]),
        ([], False, ["Ask me again", "Drop it"]),
        # A task that comes round again is not dropped for one question.
        (["Yes", "No"], True, ["Choose one", "Ask me again"]),
    ],
)
def test_a_missed_question_is_still_answered_asked_again_or_dropped(
    choices: list[str], is_repeating: bool, labels: list[str]
) -> None:
    missed = _ask(TaskNeed.QUESTION, choices=choices, is_missed=True, happened="x")
    ways = ways_of(missed, is_repeating=is_repeating)
    assert [each.label for each in ways.buttons] == labels
    assert ways.later == []


def test_nothing_can_be_pressed_while_gaia_looks_into_what_was_asked_back() -> None:
    ways = ways_of(
        _ask(TaskNeed.QUESTION, choices=["Yes", "No"], asked_back="Why?"), is_repeating=False
    )
    assert ways.buttons == [] and ways.field is None and ways.later == []


def test_mails_nobody_got_wait_for_an_address_or_are_left_out() -> None:
    full = _ask(TaskNeed.UNDELIVERED, choices=["Send again"], mails=[_lost("Ana"), _lost("Ben")])
    again, leave = ways_of(full, is_repeating=False).buttons
    assert (again.answer, again.words) == (LinkAnswer.SAY, "Send again")
    assert (leave.label, leave.answer) == ("Leave them out", LinkAnswer.NO)
    wrong = ways_of(_ask(TaskNeed.UNDELIVERED, mails=[_lost(None)]), is_repeating=False)
    assert [each.label for each in wrong.buttons] == ["Leave it out"]
    assert wrong.field is not None and wrong.field.label == "Give another address"


def test_a_lost_watch_takes_the_place_found_or_another_or_stops() -> None:
    there = AskElsewhere(site="LinkedIn", url="https://linkedin.example", reads="3 there now")
    found = ways_of(_ask(TaskNeed.BLIND, elsewhere=there), is_repeating=True)
    assert [(each.label, each.answer) for each in found.buttons] == [
        ("Watch LinkedIn", LinkAnswer.YES),
        ("Stop watching", LinkAnswer.DROP),
    ]
    # A site's name can be longer than a phone's button is wide.
    assert found.buttons[0].short == "Watch it there"
    assert found.field is not None
    signed_out = ways_of(_ask(TaskNeed.BLIND, connects="slack"), is_repeating=True)
    assert [each.label for each in signed_out.buttons] == ["Sign in", "Stop watching"]
    assert signed_out.field is None


@pytest.mark.parametrize(
    ("kind", "connects", "label", "opens"),
    [
        (TaskNeed.CONNECT, "slack", "Connect", ButtonOpens.SIGN_IN),
        (TaskNeed.RECONNECT, "slack", "Sign in", ButtonOpens.SIGN_IN),
        (TaskNeed.RECONNECT, None, "Fix it", ButtonOpens.SETTINGS),
        (TaskNeed.CONNECT, None, "Fix it", ButtonOpens.SETTINGS),
        (TaskNeed.BROKEN_LINK, None, "Choose when it starts", ButtonOpens.START),
    ],
)
def test_what_no_answer_puts_right_opens_where_it_is(
    kind: TaskNeed, connects: str | None, label: str, opens: ButtonOpens
) -> None:
    [button] = ways_of(_ask(kind, connects=connects), is_repeating=False).buttons
    assert (button.label, button.opens, button.answer) == (label, opens, None)


@pytest.mark.parametrize(
    ("kind", "label"),
    [
        (TaskNeed.CONNECT, "Connect Google Drive"),
        (TaskNeed.RECONNECT, "Sign in to Google Drive"),
    ],
)
def test_a_missing_app_is_named_on_its_button_and_can_be_done_without(
    kind: TaskNeed, label: str
) -> None:
    ways = ways_of(_ask(kind, connects="drive", connects_name="Google Drive"), is_repeating=False)
    assert [each.label for each in ways.buttons] == [label]
    assert ways.field is not None
    assert ways.field.label == "Or say what to use instead"


def test_every_kind_of_ask_has_a_way_to_answer_it() -> None:
    for kind in TaskNeed:
        ask = _ask(kind, draft=DRAFT, actions=[_mail("ana")])
        ways = ways_of(ask, is_repeating=False)
        assert ways.buttons or ways.field, kind


@pytest.mark.parametrize(
    ("now", "times"),
    [
        (
            "2027-01-06T12:00",
            {"Tonight": "01-06T20", "Tomorrow": "01-07T09", "Monday": "01-11T09"},
        ),
        # Too near to be put off to.
        ("2027-01-06T19:01", {"Tomorrow": "01-07T09", "Monday": "01-11T09"}),
        ("2027-01-06T19:00", {"Tonight": "01-06T20", "Tomorrow": "01-07T09", "Monday": "01-11T09"}),
        # Tomorrow is Monday.
        ("2027-01-10T12:00", {"Tonight": "01-10T20", "Tomorrow": "01-11T09"}),
        (
            "2027-01-11T12:00",
            {"Tonight": "01-11T20", "Tomorrow": "01-12T09", "Next Monday": "01-18T09"},
        ),
    ],
)
def test_an_ask_is_put_off_to_times_on_the_users_clock(now: str, times: dict[str, str]) -> None:
    here = datetime.fromisoformat(now).replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    offered = times_from(here)
    assert {each.label: f"{each.at:%m-%dT%H}" for each in offered} == times
    assert all(each.at.utcoffset() == timedelta(hours=5, minutes=30) for each in offered)
    assert {each.when for each in offered} <= {"8 PM", "9 AM"}
    assert offered[-1].said.startswith("Back ")


def test_nothing_is_put_off_past_the_time_its_answer_is_of_use() -> None:
    tonight = NOON.replace(hour=20)
    for by, labels in (
        (tonight + timedelta(minutes=1), ["Tonight"]),
        (tonight, []),
        (None, ["Tonight", "Tomorrow", "Monday"]),
    ):
        ways = ways_of(_ask(TaskNeed.QUESTION, answer_by=by), is_repeating=False)
        assert [each.label for each in ways.later] == labels


def test_a_payment_says_what_it_takes_on_its_button() -> None:
    buy = BOOK.model_copy(update={"cost": AskCost(total="$23.40")})
    yes, no = ways_of(_ask(TaskNeed.APPROVAL, actions=[buy]), is_repeating=False).buttons
    assert (yes.label, no.label) == ("Pay $23.40", "No")


# ---- the samples the web draws its made-up asks with ----

_SAMPLES = REPO_ROOT / "apps/web/src/features/tasks/dev/flows/ways.fixture.json"
#: Set to write the samples from here instead of comparing against them.
_REWRITE = "REWRITE_WAYS_FIXTURE"
_PLACE = AskElsewhere(site="LinkedIn", url="https://linkedin.example", reads="3 there now")
_PAID = BOOK.model_copy(update={"cost": AskCost(total="$23.40")})
_EVERY_WAY: dict[str, TaskAskResponse] = {
    "a reply": _ask(TaskNeed.DRAFT, draft=DRAFT),
    "one mail": _ask(TaskNeed.APPROVAL, actions=[_mail("ana")]),
    "several mails": _ask(TaskNeed.APPROVAL, actions=[_mail("ana"), _mail("ben")]),
    "one thing": _ask(TaskNeed.APPROVAL, actions=[BOOK]),
    "several things": _ask(TaskNeed.APPROVAL, actions=[BOOK, _mail("ana")]),
    "a payment": _ask(TaskNeed.APPROVAL, actions=[_PAID]),
    "a mail to send again": _ask(
        TaskNeed.APPROVAL, actions=[_mail("ana")], mails=[_lost("Ana", MailFate.RETURNED)]
    ),
    "a choice": _ask(TaskNeed.QUESTION, choices=["Matte", "Glossy"]),
    "a comparison": _ask(TaskNeed.QUESTION, options=[AskOption(name="TP 0439", facts=[])]),
    "a time": _ask(TaskNeed.QUESTION, takes_minutes=30),
    "a yes or no": _ask(TaskNeed.QUESTION, choices=["No", "Yes"]),
    "a question in words": _ask(TaskNeed.QUESTION),
    "a question asked back": _ask(TaskNeed.QUESTION, asked_back="Why?"),
    "a missed choice": _ask(TaskNeed.QUESTION, is_missed=True, choices=["Matte", "Glossy"]),
    "a missed question": _ask(TaskNeed.QUESTION, is_missed=True),
    "a mail with no address": _ask(TaskNeed.UNDELIVERED, mails=[_lost("Ana")]),
    "two mails with no address": _ask(
        TaskNeed.UNDELIVERED, mails=[_lost("Ana"), _lost("Ben"), _lost("Cy", MailFate.WENT_OUT)]
    ),
    "a full inbox": _ask(TaskNeed.UNDELIVERED, choices=["Send again"], mails=[_lost(None)]),
    "a result": _ask(TaskNeed.READ, result="Done"),
    "an app to connect": _ask(TaskNeed.CONNECT, connects="slack", connects_name="Slack"),
    "an app to sign in to": _ask(TaskNeed.RECONNECT, connects="slack", connects_name="Slack"),
    "an app nobody knows": _ask(TaskNeed.RECONNECT),
    "a lost watch": _ask(TaskNeed.BLIND),
    "a lost watch with another place": _ask(TaskNeed.BLIND, elsewhere=_PLACE),
    "a lost watch behind a sign-in": _ask(TaskNeed.BLIND, connects="slack"),
    "a lost start": _ask(TaskNeed.BROKEN_LINK),
}


def test_the_web_draws_made_up_asks_with_the_ways_given_here() -> None:
    samples = [
        {
            "name": name,
            "ask": ask.model_dump(mode="json", exclude={"ways"}),
            "ways": ways_of(ask, is_repeating=False).model_dump(mode="json", exclude={"later"}),
        }
        for name, ask in _EVERY_WAY.items()
    ]
    if os.environ.get(_REWRITE):
        _SAMPLES.write_text(json.dumps(samples, indent=2, ensure_ascii=False) + "\n")
    assert json.loads(_SAMPLES.read_text()) == samples
    assert {ask.kind for ask in _EVERY_WAY.values()} == set(TaskNeed)
