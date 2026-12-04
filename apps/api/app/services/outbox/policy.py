"""The decision on a report: tell the user now, or record it and never alert.

Pure: a report and what the Judge made of it in, a Decision out, no I/O, so every rule is
provable without a database. The Judge decides what an item means; this decides how far that
may move the outbox: it can raise urgency up to a cap, lower it only where the item is not the
user's own words or a security notice, and record an item as not worth telling only when it
is sure. Holds, the budget and quiet hours slot in as further inputs and kinds of Decision.
"""

from dataclasses import dataclass
from enum import StrEnum

from app.constants.agents import OutcomeState
from app.constants.outbox_judge import (
    JUDGE_ANSWER_SUPPRESS_PROBABILITY,
    JUDGE_INTERRUPT_DAILY_CAP,
)
from app.models.ownership_models import DeliveryTiming
from app.services.outbox.judge_models import (
    Deadline,
    JudgeVerdict,
    Relevance,
    Sensitivity,
)
from app.services.outbox.models import (
    ComposeMode,
    DropReason,
    Initiative,
    NoticeOutcome,
    NoticeReport,
    OutboxReport,
    RunReport,
    UrgencyClass,
)

_RECORD_ONLY_OUTCOMES: dict[OutcomeState, DropReason] = {
    OutcomeState.NOTHING_NEW: DropReason.NOTHING_NEW,
    OutcomeState.CANCELLED: DropReason.CANCELLED,
}

_NOT_WORTH_TELLING_REASONS: dict[Relevance, DropReason] = {
    Relevance.ALREADY_KNOWN: DropReason.ALREADY_KNOWN,
    Relevance.MOOT: DropReason.MOOT,
    Relevance.SUPERSEDED: DropReason.SUPERSEDED,
    Relevance.DUPLICATE: DropReason.DUPLICATE,
    Relevance.UNWANTED: DropReason.UNWANTED,
}

_RUN_OUTCOMES_THE_USER_MUST_ACT_ON = frozenset(
    {
        OutcomeState.NEEDS_YOU,
        OutcomeState.FAILED,
        OutcomeState.PARTIAL,
        OutcomeState.BLOCKED,
        OutcomeState.UNVERIFIED,
    }
)
_NOTICE_OUTCOMES_THE_USER_MUST_ACT_ON = frozenset({NoticeOutcome.NEEDS_YOU, NoticeOutcome.FAILED})

#: A delivery timing the user chose themselves: they asked to be told at that moment.
_USER_SET_TIMINGS = frozenset({DeliveryTiming.THE_MOMENT, DeliveryTiming.AT_TIME})


class DecisionKind(StrEnum):
    """What the outbox does with a report."""

    SEND_NOW = "send_now"
    RECORD_ONLY = "record_only"


#: What only a telling can make true: the user cannot already know it if GAIA never said it.
_KNOWN_FROM_TELLING = frozenset({Relevance.ALREADY_KNOWN, Relevance.DUPLICATE})


@dataclass(frozen=True, slots=True)
class Decision:
    """The outcome of the policy for one report; drop_reason is set exactly when it is RECORD_ONLY."""

    kind: DecisionKind
    urgency: UrgencyClass
    mode: ComposeMode
    drop_reason: DropReason | None = None
    sensitivity: Sensitivity = Sensitivity.NONE
    #: The Judge raised this item to interrupt, so it counts against the daily cap.
    raised_interrupt: bool = False
    #: The Judge asked for an interrupt the cap refused; the item is timely instead.
    interrupt_capped: bool = False


def is_missed(report: OutboxReport) -> bool:
    """Whether the report says a scheduled occurrence was missed: it is told as a catch-up, never as the moment."""
    return isinstance(report, NoticeReport) and report.outcome is NoticeOutcome.LATE


def is_answer(report: OutboxReport) -> bool:
    """Whether the user asked for it, or scheduled it themselves and it came on time: never an unsolicited update."""
    return not is_missed(report) and report.initiative in {
        Initiative.ASKED,
        Initiative.USER_SCHEDULED,
    }


def _requires_user_action(report: OutboxReport) -> bool:
    match report:
        case RunReport(report=task_report):
            return task_report.outcome in _RUN_OUTCOMES_THE_USER_MUST_ACT_ON
        case NoticeReport(outcome=outcome):
            return outcome in _NOTICE_OUTCOMES_THE_USER_MUST_ACT_ON


def urgency_of(report: OutboxReport) -> UrgencyClass:
    """Return how much the report may interrupt, from what its creator chose and what it says."""
    policy = report.delivery_policy
    if is_missed(report):
        return UrgencyClass.BACKGROUND
    if policy.timing in _USER_SET_TIMINGS and policy.may_wake:
        return UrgencyClass.INTERRUPT
    if _requires_user_action(report):
        return UrgencyClass.TIMELY
    if report.initiative is Initiative.SELF_INITIATED:
        return UrgencyClass.BACKGROUND
    return UrgencyClass.ROUTINE


def must_include(urgency: UrgencyClass, report: OutboxReport) -> bool:
    """Whether a message covering this item has to say it: an answer, a missed occurrence, or timely and above."""
    return is_answer(report) or is_missed(report) or urgency >= UrgencyClass.TIMELY


def waits_for_batch(report: OutboxReport) -> bool:
    """Whether the report waits for its user's other reports before it is judged.

    Answers and interrupts are told as soon as they are judged; everything else gives
    its user's other reports a chance to arrive, so the Judge sees them together.
    """
    return not is_answer(report) and urgency_of(report) is not UrgencyClass.INTERRUPT


def _mode_of(urgency: UrgencyClass, report: OutboxReport) -> ComposeMode:
    if urgency is UrgencyClass.INTERRUPT:
        return ComposeMode.INTERRUPT
    return ComposeMode.ANSWER if is_answer(report) else ComposeMode.UNSOLICITED


def is_progress(report: OutboxReport) -> bool:
    """Whether the report only says where a run is on its way, which is for someone watching it live."""
    return isinstance(report, NoticeReport) and report.outcome is NoticeOutcome.PROGRESS


def is_waiting_on_its_approvals(report: OutboxReport) -> bool:
    """Whether a run needs the user only for approvals it proposed, which ask in their own notices."""
    return (
        isinstance(report, RunReport)
        and report.report.outcome is OutcomeState.NEEDS_YOU
        and bool(report.pending_approvals)
    )


def _quiet_outcome_reason(report: OutboxReport) -> DropReason | None:
    """Return why a run or check that nobody asked about this time says nothing worth telling, or None."""
    match report:
        case RunReport(report=task_report):
            return _RECORD_ONLY_OUTCOMES.get(task_report.outcome)
        case NoticeReport(outcome=NoticeOutcome.NOTHING_NEW):
            return DropReason.NOTHING_NEW
        case NoticeReport():
            return None


def record_only_reason(report: OutboxReport, *, watched_live: bool) -> DropReason | None:
    """Return why a report is recorded and never alerted whatever anyone thinks of it, or None.

    These are the Judge-free decisions: nothing for the Judge to read. A report the user asked for is
    always told, even when it found nothing or was cancelled: they are waiting to hear. watched_live says whether
    the user is on the surface the report's subject lives on now; only progress depends on it.
    """
    if is_progress(report) and not watched_live:
        return DropReason.NOT_WATCHING
    if is_waiting_on_its_approvals(report):
        return DropReason.ASKED_AS_APPROVAL
    if report.initiative is not Initiative.ASKED:
        reason = _quiet_outcome_reason(report)
        if reason is not None:
            return reason
    if not report.delivery_policy.notify and not _requires_user_action(report):
        return DropReason.USER_MUTED
    return None


def is_judge_free(report: OutboxReport, *, watched_live: bool) -> bool:
    """Whether the Rails decide a report alone, without the Judge or the batch window.

    Recorded-only reports have nothing to read; progress someone is watching and fixed
    prerendered copy are worth nothing late, so no model call and no wait stands in their way.
    """
    return (
        record_only_reason(report, watched_live=watched_live) is not None
        or is_progress(report)
        or (isinstance(report, NoticeReport) and report.prerendered is not None)
    )


def is_security_notice(verdict: JudgeVerdict) -> bool:
    """Whether the Judge called the item a genuine security alert, or it carries credentials: never quieted."""
    return (
        verdict.security_notice and not verdict.suspicious
    ) or verdict.sensitivity is Sensitivity.CREDENTIALS


def is_users_own(report: OutboxReport, producer: UrgencyClass) -> bool:
    """Whether the item is the user's own words or timing: an answer, a reminder, or "the moment"."""
    return (
        is_answer(report)
        or report.delivery_policy.timing in _USER_SET_TIMINGS
        or producer is UrgencyClass.INTERRUPT
    )


def _not_worth_telling(
    report: OutboxReport, producer: UrgencyClass, verdict: JudgeVerdict, *, told_before: bool
) -> DropReason | None:
    """Return why the item is recorded only, when the Judge is sure enough that it is not worth telling."""
    reason = _NOT_WORTH_TELLING_REASONS.get(verdict.relevance)
    if reason is None:
        return None
    # A security notice is never dropped, unless a newer item replaces it: that one is told instead.
    if is_security_notice(verdict) and verdict.relevance is not Relevance.SUPERSEDED:
        return None
    known_from_telling = verdict.relevance in _KNOWN_FROM_TELLING
    if report.initiative is Initiative.ASKED and known_from_telling and not told_before:
        return None
    # The certainty bar guards the user's own item from a Judge guessing it no longer matters; a
    # repeat of what the ledger shows GAIA already said is not a guess, so it needs no bar.
    repeat_of_a_telling = known_from_telling and told_before
    if (
        is_users_own(report, producer)
        and not repeat_of_a_telling
        and verdict.not_worth_probability < JUDGE_ANSWER_SUPPRESS_PROBABILITY
    ):
        return None
    # A duplicate the ledger cannot confirm is not hidden when it carries a deadline: it may be the only telling.
    if (
        verdict.relevance is Relevance.DUPLICATE
        and not told_before
        and verdict.urgency >= UrgencyClass.TIMELY
        and verdict.deadline is not Deadline.NONE
    ):
        return None
    return reason


@dataclass(frozen=True, slots=True)
class _Urgency:
    urgency: UrgencyClass
    raised_interrupt: bool = False
    interrupt_capped: bool = False


def _judged_urgency(report: OutboxReport, verdict: JudgeVerdict) -> UrgencyClass:
    """Return the urgency the Judge's answers amount to: a user waiting on an answer that expires overnight at a set time loses it by morning, so it interrupts."""
    expires_overnight = (
        verdict.deadline is Deadline.BEFORE_A_TIME_TONIGHT
        and verdict.urgency >= UrgencyClass.TIMELY
    )
    return UrgencyClass.INTERRUPT if expires_overnight and is_answer(report) else verdict.urgency


def _authorized_urgency(
    report: OutboxReport, producer: UrgencyClass, verdict: JudgeVerdict, raised_today: int
) -> _Urgency:
    judged = _judged_urgency(report, verdict)
    if judged > producer:
        if judged is not UrgencyClass.INTERRUPT:
            return _Urgency(judged)
        if raised_today >= JUDGE_INTERRUPT_DAILY_CAP:
            return _Urgency(max(producer, UrgencyClass.TIMELY), interrupt_capped=True)
        return _Urgency(judged, raised_interrupt=True)
    if is_users_own(report, producer) or is_security_notice(verdict):
        return _Urgency(producer)
    return _Urgency(judged)


def decide(
    report: OutboxReport,
    verdict: JudgeVerdict | None,
    *,
    watched_live: bool = False,
    interrupts_raised_today: int = 0,
    told_before: bool = False,
) -> Decision:
    """Decide what the outbox does with a report that is new and still to be told.

    verdict is None when the Judge was not asked or could not answer: the Rails then decide
    from what the producer set. watched_live only matters for progress. told_before says the ledger
    holds a sent message covering the report's subject, series or fact: an answer is recorded as
    already known or a duplicate only then, since the user cannot know what GAIA never said.
    """
    producer = urgency_of(report)
    reason = record_only_reason(report, watched_live=watched_live)
    if reason is not None:
        return Decision(DecisionKind.RECORD_ONLY, producer, _mode_of(producer, report), reason)
    if verdict is None:
        return Decision(DecisionKind.SEND_NOW, producer, _mode_of(producer, report))
    authorized = _authorized_urgency(report, producer, verdict, interrupts_raised_today)
    mode = _mode_of(authorized.urgency, report)
    reason = _not_worth_telling(report, producer, verdict, told_before=told_before)
    if reason is not None:
        return Decision(
            DecisionKind.RECORD_ONLY,
            authorized.urgency,
            mode,
            reason,
            verdict.sensitivity,
        )
    return Decision(
        DecisionKind.SEND_NOW,
        authorized.urgency,
        mode,
        sensitivity=verdict.sensitivity,
        raised_interrupt=authorized.raised_interrupt,
        interrupt_capped=authorized.interrupt_capped,
    )
