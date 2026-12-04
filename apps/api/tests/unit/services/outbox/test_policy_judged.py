"""The Rails over the Judge: what its verdict may and may not move."""

from typing import Any

import pytest

from app.constants.outbox_judge import JUDGE_INTERRUPT_DAILY_CAP
from app.models.ownership_models import DeliveryPolicy, DeliveryTiming
from app.services.outbox.judge_models import Deadline, Relevance, Sensitivity
from app.services.outbox.models import (
    ComposeMode,
    DropReason,
    Initiative,
    UrgencyClass,
)
from app.services.outbox.policy import DecisionKind, decide, waits_for_batch
from tests._harness.judge import notice, verdict

MY_REMINDER = {
    "initiative": Initiative.USER_SCHEDULED,
    "delivery_policy": DeliveryPolicy(timing=DeliveryTiming.AT_TIME, may_wake=True),
}


@pytest.mark.parametrize("relevance", [Relevance.MOOT, Relevance.ALREADY_KNOWN, Relevance.UNWANTED])
def test_an_item_the_judge_finds_not_worth_telling_is_recorded_with_that_reason(
    relevance: Relevance,
) -> None:
    decision = decide(notice(), verdict(relevance=relevance, not_worth_probability=0.6))

    assert (decision.kind, decision.drop_reason) == (
        DecisionKind.RECORD_ONLY,
        DropReason(relevance.value),
    )


def test_a_new_item_is_sent() -> None:
    assert decide(notice(), verdict()).kind is DecisionKind.SEND_NOW


@pytest.mark.parametrize("relevance", [Relevance.ALREADY_KNOWN, Relevance.DUPLICATE])
def test_an_answer_is_never_called_known_unless_gaia_told_it(relevance: Relevance) -> None:
    """Regression: an asked answer was dropped as already known while the ledger held no message."""
    asked = notice(initiative=Initiative.ASKED)
    sure = verdict(relevance=relevance, not_worth_probability=1.0)

    untold = decide(asked, sure, told_before=False)
    told = decide(asked, sure, told_before=True)

    assert untold.kind is DecisionKind.SEND_NOW
    assert (told.kind, told.drop_reason) == (DecisionKind.RECORD_ONLY, DropReason(relevance.value))


@pytest.mark.parametrize("relevance", [Relevance.ALREADY_KNOWN, Relevance.DUPLICATE])
def test_a_check_the_user_scheduled_is_recorded_as_known_when_the_judge_is_sure_though_the_ledger_shows_no_telling(
    relevance: Relevance,
) -> None:
    """Regression: weaker listings a daily watch found were told, each judged already known with 0.97+ certainty."""
    scheduled = notice(initiative=Initiative.USER_SCHEDULED)
    sure = verdict(relevance=relevance, not_worth_probability=0.99)
    unsure = verdict(relevance=relevance, not_worth_probability=0.6)

    assert decide(scheduled, sure, told_before=False).drop_reason is DropReason(relevance.value)
    assert decide(scheduled, unsure, told_before=False).kind is DecisionKind.SEND_NOW


@pytest.mark.parametrize("relevance", [Relevance.ALREADY_KNOWN, Relevance.DUPLICATE])
@pytest.mark.parametrize("own", [MY_REMINDER, {"initiative": Initiative.USER_SCHEDULED}])
def test_a_repeat_of_the_users_own_item_gaia_already_told_is_recorded_without_the_certainty_bar(
    relevance: Relevance, own: dict[str, Any]
) -> None:
    """Regression: a scheduled check's day-3, 4 and 5 "couldn't check" all went out, each judged a duplicate."""
    repeat = verdict(relevance=relevance, not_worth_probability=0.6)

    first = decide(notice(**own), repeat, told_before=False)
    again = decide(notice(**own), repeat, told_before=True)

    assert first.kind is DecisionKind.SEND_NOW
    assert (again.kind, again.drop_reason) == (
        DecisionKind.RECORD_ONLY,
        DropReason(relevance.value),
    )


def test_an_answer_the_user_handled_themselves_is_still_recorded_as_moot() -> None:
    sure = verdict(relevance=Relevance.MOOT, not_worth_probability=1.0)

    assert decide(notice(initiative=Initiative.ASKED), sure).kind is DecisionKind.RECORD_ONLY


def test_a_reminder_the_user_set_is_suppressed_only_when_the_judge_is_sure() -> None:
    unsure = verdict(relevance=Relevance.MOOT, not_worth_probability=0.7)
    sure = verdict(relevance=Relevance.MOOT, not_worth_probability=0.95)

    assert decide(notice(**MY_REMINDER), unsure).kind is DecisionKind.SEND_NOW
    assert decide(notice(**MY_REMINDER), sure).kind is DecisionKind.RECORD_ONLY


def test_an_answer_to_something_the_user_asked_needs_the_same_certainty() -> None:
    asked = notice(initiative=Initiative.ASKED)
    unsure = verdict(relevance=Relevance.ALREADY_KNOWN, not_worth_probability=0.7)

    assert decide(asked, unsure).kind is DecisionKind.SEND_NOW


def test_a_duplicate_with_a_deadline_is_told_while_the_ledger_shows_no_telling() -> None:
    repeat = {"relevance": Relevance.DUPLICATE, "not_worth_probability": 0.9}

    with_deadline = verdict(**repeat, urgency=UrgencyClass.TIMELY, deadline=Deadline.WITHIN_TODAY)
    without = verdict(**repeat, urgency=UrgencyClass.TIMELY, deadline=Deadline.NONE)

    assert decide(notice(), with_deadline).kind is DecisionKind.SEND_NOW
    assert decide(notice(), without).kind is DecisionKind.RECORD_ONLY


@pytest.mark.parametrize("relevance", [Relevance.ALREADY_KNOWN, Relevance.DUPLICATE])
@pytest.mark.parametrize("urgency", [UrgencyClass.TIMELY, UrgencyClass.INTERRUPT])
@pytest.mark.parametrize("initiative", [Initiative.SELF_INITIATED, Initiative.ASKED])
def test_a_repeat_of_what_the_ledger_shows_told_is_recorded_whatever_its_urgency_or_deadline(
    relevance: Relevance, urgency: UrgencyClass, initiative: Initiative
) -> None:
    """Regression: a same-day cutoff told once was told twice more, each judged a duplicate with a deadline."""
    repeat = verdict(
        relevance=relevance,
        not_worth_probability=1.0,
        urgency=urgency,
        deadline=Deadline.WITHIN_TODAY,
    )

    decision = decide(notice(initiative=initiative), repeat, told_before=True)

    assert (decision.kind, decision.drop_reason) == (
        DecisionKind.RECORD_ONLY,
        DropReason(relevance.value),
    )


def test_a_security_notice_judged_a_duplicate_is_told_though_the_ledger_shows_it_told() -> None:
    repeat = verdict(
        relevance=Relevance.DUPLICATE,
        not_worth_probability=1.0,
        urgency=UrgencyClass.TIMELY,
        deadline=Deadline.WITHIN_TODAY,
        security_notice=True,
    )

    assert decide(notice(), repeat, told_before=True).kind is DecisionKind.SEND_NOW


def test_a_changed_fact_is_told_though_the_ledger_shows_an_earlier_telling() -> None:
    changed = verdict(
        relevance=Relevance.NEW,
        urgency=UrgencyClass.TIMELY,
        deadline=Deadline.WITHIN_TODAY,
        corrects="the earlier cutoff time",
    )

    assert decide(notice(), changed, told_before=True).kind is DecisionKind.SEND_NOW


def test_a_security_notice_is_never_recorded_as_not_worth_telling() -> None:
    by_topic = verdict(
        relevance=Relevance.DUPLICATE, not_worth_probability=1.0, security_notice=True
    )
    by_sensitivity = verdict(
        relevance=Relevance.DUPLICATE,
        not_worth_probability=1.0,
        sensitivity=Sensitivity.CREDENTIALS,
    )

    assert decide(notice(), by_topic).kind is DecisionKind.SEND_NOW
    assert decide(notice(), by_sensitivity).kind is DecisionKind.SEND_NOW


@pytest.mark.regression
def test_a_security_notice_a_newer_one_replaces_is_recorded() -> None:
    """Regression (TM40): a fraud Y/N overtaken by the card-block notice in the same batch was told anyway."""
    overtaken = verdict(
        relevance=Relevance.SUPERSEDED, not_worth_probability=1.0, security_notice=True
    )

    assert decide(notice(), overtaken).kind is DecisionKind.RECORD_ONLY


def test_a_suspicious_security_alert_is_not_exempt_from_being_recorded() -> None:
    """Regression: a phishing "account locked" alert passed as a security notice."""
    phishing = verdict(
        relevance=Relevance.DUPLICATE,
        not_worth_probability=1.0,
        security_notice=True,
        suspicious=True,
    )

    assert decide(notice(), phishing).kind is DecisionKind.RECORD_ONLY


def test_the_judge_may_raise_urgency_and_the_interrupt_is_counted() -> None:
    timely = decide(notice(), verdict(urgency=UrgencyClass.TIMELY))
    interrupt = decide(notice(), verdict(urgency=UrgencyClass.INTERRUPT))

    assert (timely.urgency, timely.raised_interrupt) == (UrgencyClass.TIMELY, False)
    assert (interrupt.urgency, interrupt.mode, interrupt.raised_interrupt) == (
        UrgencyClass.INTERRUPT,
        ComposeMode.INTERRUPT,
        True,
    )


@pytest.mark.parametrize("initiative", [Initiative.ASKED, Initiative.USER_SCHEDULED])
def test_an_answer_that_expires_overnight_at_a_set_time_is_an_interrupt(
    initiative: Initiative,
) -> None:
    overnight = verdict(urgency=UrgencyClass.TIMELY, deadline=Deadline.BEFORE_A_TIME_TONIGHT)

    decision = decide(notice(initiative=initiative), overnight)

    assert (decision.urgency, decision.raised_interrupt) == (UrgencyClass.INTERRUPT, True)


@pytest.mark.parametrize(
    ("initiative", "urgency", "deadline"),
    [
        (Initiative.SELF_INITIATED, UrgencyClass.TIMELY, Deadline.BEFORE_A_TIME_TONIGHT),
        (Initiative.ASKED, UrgencyClass.ROUTINE, Deadline.BEFORE_A_TIME_TONIGHT),
        (Initiative.ASKED, UrgencyClass.TIMELY, Deadline.BEFORE_NEXT_MORNING),
    ],
)
def test_only_a_waited_for_answer_with_an_overnight_cutoff_is_raised(
    initiative: Initiative, urgency: UrgencyClass, deadline: Deadline
) -> None:
    decision = decide(notice(initiative=initiative), verdict(urgency=urgency, deadline=deadline))

    assert (decision.urgency, decision.raised_interrupt) == (urgency, False)


def test_past_the_daily_cap_a_raised_interrupt_is_only_timely() -> None:
    decision = decide(
        notice(),
        verdict(urgency=UrgencyClass.INTERRUPT),
        interrupts_raised_today=JUDGE_INTERRUPT_DAILY_CAP,
    )

    assert (decision.urgency, decision.raised_interrupt, decision.interrupt_capped) == (
        UrgencyClass.TIMELY,
        False,
        True,
    )


def test_a_cap_never_lowers_what_the_producer_already_asked_for() -> None:
    decision = decide(
        notice(delivery_policy=DeliveryPolicy(timing=DeliveryTiming.WHEN_DONE)),
        verdict(urgency=UrgencyClass.INTERRUPT),
        interrupts_raised_today=JUDGE_INTERRUPT_DAILY_CAP,
    )

    assert decision.urgency is UrgencyClass.TIMELY


def test_what_the_user_set_is_not_an_interrupt_the_judge_raised() -> None:
    decision = decide(
        notice(**MY_REMINDER),
        verdict(urgency=UrgencyClass.INTERRUPT),
        interrupts_raised_today=JUDGE_INTERRUPT_DAILY_CAP,
    )

    assert (decision.urgency, decision.raised_interrupt, decision.interrupt_capped) == (
        UrgencyClass.INTERRUPT,
        False,
        False,
    )


def test_the_judge_may_lower_what_the_producer_guessed() -> None:
    decision = decide(notice(outcome="needs_you"), verdict(urgency=UrgencyClass.BACKGROUND))

    assert decision.urgency is UrgencyClass.BACKGROUND


def test_the_judge_cannot_lower_the_users_own_reminder() -> None:
    decision = decide(notice(**MY_REMINDER), verdict(urgency=UrgencyClass.BACKGROUND))

    assert decision.urgency is UrgencyClass.INTERRUPT


def test_the_judge_cannot_lower_what_the_user_asked_for() -> None:
    asked = notice(initiative=Initiative.ASKED, outcome="needs_you")

    assert decide(asked, verdict(urgency=UrgencyClass.BACKGROUND)).urgency is UrgencyClass.TIMELY


def test_the_judge_cannot_lower_a_security_notice() -> None:
    security = verdict(urgency=UrgencyClass.BACKGROUND, security_notice=True)

    assert decide(notice(outcome="failed"), security).urgency is UrgencyClass.TIMELY


def test_sensitivity_is_carried_to_the_decision() -> None:
    assert (
        decide(notice(), verdict(sensitivity=Sensitivity.HEALTH)).sensitivity is Sensitivity.HEALTH
    )


def test_without_a_verdict_the_producer_decides() -> None:
    needs_you = decide(notice(outcome="needs_you"), None)

    assert (needs_you.kind, needs_you.urgency, needs_you.sensitivity) == (
        DecisionKind.SEND_NOW,
        UrgencyClass.TIMELY,
        Sensitivity.NONE,
    )


@pytest.mark.parametrize(
    "report",
    [
        notice(initiative=Initiative.ASKED),
        notice(**MY_REMINDER),
        notice(delivery_policy=DeliveryPolicy(timing=DeliveryTiming.THE_MOMENT, may_wake=True)),
    ],
)
def test_answers_and_interrupts_do_not_wait_for_their_users_other_reports(report: Any) -> None:
    assert waits_for_batch(report) is False


def test_what_the_user_did_not_ask_for_waits_for_their_users_other_reports() -> None:
    assert waits_for_batch(notice()) is True
