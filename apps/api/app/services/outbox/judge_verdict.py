"""Reading the Judge's answers into a JudgeVerdict: pure, so every threshold is provable without a model.

Both passes answer the same questions. The Decisions API returns a probability per choice; the
reasoning model returns one choice, read as a probability of 1 for it and 0 for the rest, except a
worth_telling of no, which carries the confidence the model stated for it.
"""

from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
import hashlib

from app.constants.outbox_judge import (
    JUDGE_GATE_QUESTIONS,
    JUDGE_INTERRUPT_PROBABILITY,
    JUDGE_NO_WAIT,
    JUDGE_NOT_WORTH_PROBABILITY,
    JUDGE_SECURITY_PROBABILITY,
    JUDGE_SUSPICIOUS_PROBABILITY,
    JUDGE_TIMELY_PROBABILITY,
    JudgeQuestion,
)
from app.models.quiet_hours_models import QuietHours
from app.services.outbox.judge_models import (
    NOT_WORTH_TELLING,
    Authenticity,
    Deadline,
    JudgePass,
    JudgeVerdict,
    Moment,
    ReasoningAnswer,
    Relevance,
    Sensitivity,
    UrgencyAnswer,
    YesNo,
)
from app.services.outbox.models import OutboxReport, UrgencyClass, facts_of
from app.utils.timezone import Timezone, as_utc
from shared.py.utils.slugify import slugify

_NOT_NEW = tuple(relevance for relevance in Relevance if relevance in NOT_WORTH_TELLING)
_WITHIN_1H = timedelta(hours=1)
_ONE_DAY = timedelta(days=1)
_FACT_KEY_SLUG_CHARS = 60
_FACT_KEY_DIGEST_CHARS = 8


class JudgeAnswerError(ValueError):
    """The Judge's answer cannot be read: a choice it was not offered, or a run that does not exist."""


@dataclass(frozen=True, slots=True)
class ChoiceAnswer:
    """One question's answer: the choice, the probability of each choice, and how sure the model was."""

    choice: str
    probabilities: Mapping[str, float] = field(default_factory=dict)
    confidence: float | None = None

    def probability(self, value: str) -> float:
        """Return P(value); without probabilities, 1 for the chosen value and 0 for the rest."""
        if self.probabilities:
            return self.probabilities.get(value, 0.0)
        return 1.0 if self.choice == value else 0.0


@dataclass(frozen=True, slots=True)
class PassAnswers:
    """What one pass answered; the reasoning pass also carries the free-form facts a choice cannot."""

    answers: Mapping[JudgeQuestion, ChoiceAnswer]
    free_form: ReasoningAnswer | None = None
    #: What the pass cost, as the API reported it; zero where the transport reports none.
    input_tokens: int = 0
    output_tokens: int = 0

    def get(self, question: JudgeQuestion) -> ChoiceAnswer:
        """Return the answer to a question; raise when the pass skipped one it must answer."""
        answer = self.answers.get(question)
        if answer is None:
            raise JudgeAnswerError(f"the Judge gave no answer to {question.value}")
        return answer

    def gate_confidence(self) -> float:
        """Return the least confident of the decision-driving questions; a missing confidence is none."""
        return min(self.get(question).confidence or 0.0 for question in JUDGE_GATE_QUESTIONS)


def answers_from_reasoning(answer: ReasoningAnswer) -> PassAnswers:
    """Read the reasoning model's structured answer as one choice per question."""
    chosen: dict[JudgeQuestion, str] = {
        JudgeQuestion.URGENCY: answer.urgency.value,
        JudgeQuestion.DEADLINE: answer.deadline.value,
        JudgeQuestion.RELEVANCE: answer.relevance.value,
        JudgeQuestion.SENSITIVITY: answer.sensitivity.value,
        JudgeQuestion.MOMENT: answer.moment.value,
        JudgeQuestion.AUTHENTICITY: answer.authenticity.value,
        JudgeQuestion.WORTH_TELLING: answer.worth_telling.value,
        JudgeQuestion.WITHIN_MINUTES: answer.within_minutes.value,
        JudgeQuestion.BEFORE_CHECKIN: answer.before_checkin.value,
        JudgeQuestion.SECURITY_NOTICE: answer.security_notice.value,
        JudgeQuestion.WAIT_FOR_RUN: answer.wait_for_run or JUDGE_NO_WAIT,
    }
    answers = {question: ChoiceAnswer(choice) for question, choice in chosen.items()}
    if answer.worth_telling is YesNo.NO:
        stated = answer.worth_telling_confidence
        answers[JudgeQuestion.WORTH_TELLING] = ChoiceAnswer(
            YesNo.NO, {YesNo.NO: stated, YesNo.YES: 1 - stated}
        )
    return PassAnswers(answers=answers, free_form=answer)


@dataclass(frozen=True, slots=True)
class UserClock:
    """The user's own clock: their timezone, and the hours they sleep."""

    timezone: Timezone
    quiet_hours: QuietHours


def deliver_by(deadline: Deadline, now: datetime, clock: UserClock) -> datetime | None:
    """Return the instant a deadline bucket ends at, or None when no instant follows from it."""
    local = clock.timezone.localize(now)
    match deadline:
        case Deadline.WITHIN_1H:
            return now + _WITHIN_1H
        case Deadline.WITHIN_TODAY:
            sleeps = datetime.combine(
                local.date(), time(clock.quiet_hours.start_hour), tzinfo=local.tzinfo
            )
            return max(sleeps.astimezone(UTC), now)
        case Deadline.BEFORE_NEXT_MORNING | Deadline.BEFORE_A_TIME_TONIGHT:
            wakes = datetime.combine(
                local.date(), time(clock.quiet_hours.end_hour), tzinfo=local.tzinfo
            )
            return (wakes if wakes > local else wakes + _ONE_DAY).astimezone(UTC)
        case Deadline.LATER | Deadline.NONE:
            return None


def _deliver_by(
    deadline: Deadline, valid_until: datetime | None, now: datetime, clock: UserClock
) -> datetime | None:
    """Return the instant telling must happen by: a time the item states bounds the deadline bucket, and nothing is due before now."""
    bucket = deliver_by(deadline, now, clock)
    stated = as_utc(valid_until)
    if stated is None:
        return bucket
    return max(min(bucket, stated) if bucket is not None else stated, now)


def _urgency(answers: PassAnswers) -> UrgencyClass:
    if (
        answers.get(JudgeQuestion.WITHIN_MINUTES).probability(YesNo.YES)
        >= JUDGE_INTERRUPT_PROBABILITY
    ):
        return UrgencyClass.INTERRUPT
    if answers.get(JudgeQuestion.BEFORE_CHECKIN).probability(YesNo.YES) >= JUDGE_TIMELY_PROBABILITY:
        return UrgencyClass.TIMELY
    urgency = answers.get(JudgeQuestion.URGENCY)
    routine = urgency.probability(UrgencyAnswer.ROUTINE)
    background = urgency.probability(UrgencyAnswer.BACKGROUND)
    return UrgencyClass.ROUTINE if routine >= background else UrgencyClass.BACKGROUND


def _relevance(answers: PassAnswers, not_worth_probability: float) -> Relevance:
    if not_worth_probability < JUDGE_NOT_WORTH_PROBABILITY:
        return Relevance.NEW
    relevance = answers.get(JudgeQuestion.RELEVANCE)
    reasons = {reason: relevance.probability(reason) for reason in _NOT_NEW}
    # Not worth telling with no specific reason named: the criterion is that it no longer matters.
    return (
        max(reasons, key=lambda reason: reasons[reason])
        if any(reasons.values())
        else Relevance.MOOT
    )


def _wait_for_run(answers: PassAnswers, offered_runs: Set[str]) -> str | None:
    answer = answers.answers.get(JudgeQuestion.WAIT_FOR_RUN)
    if answer is None or answer.choice == JUDGE_NO_WAIT:
        return None
    if answer.choice not in offered_runs:
        raise JudgeAnswerError(f"the Judge waits for run {answer.choice!r}, which was not offered")
    return answer.choice


def _reason(answers: PassAnswers) -> str:
    if answers.free_form is not None:
        return answers.free_form.reason
    parts = [
        f"{question.value}={answers.get(question).choice}"
        for question in (
            JudgeQuestion.WORTH_TELLING,
            JudgeQuestion.WITHIN_MINUTES,
            JudgeQuestion.BEFORE_CHECKIN,
            JudgeQuestion.DEADLINE,
        )
    ]
    return "Decisions: " + ", ".join(parts)


def build_verdict(
    answers: PassAnswers,
    *,
    decided_by: JudgePass,
    decisions_confidence: float | None,
    now: datetime,
    clock: UserClock,
    offered_runs: Set[str],
) -> JudgeVerdict:
    """Read one pass's answers into the verdict the Rails apply; raise JudgeAnswerError when they cannot be read."""
    not_worth = answers.get(JudgeQuestion.WORTH_TELLING).probability(YesNo.NO)
    sensitivity = Sensitivity(answers.get(JudgeQuestion.SENSITIVITY).choice)
    free_form = answers.free_form
    deadline = Deadline(answers.get(JudgeQuestion.DEADLINE).choice)
    valid_until = free_form.valid_until if free_form else None
    return JudgeVerdict(
        urgency=_urgency(answers),
        deadline=deadline,
        deliver_by=_deliver_by(deadline, valid_until, now, clock),
        valid_until=valid_until,
        relevance=_relevance(answers, not_worth),
        relevance_ref=free_form.relevance_ref if free_form else None,
        same_fact_key=free_form.same_fact_key if free_form else None,
        corrects=free_form.corrects if free_form else None,
        sensitivity=sensitivity,
        audience_ok_for_group=sensitivity is Sensitivity.NONE,
        topics=free_form.topics if free_form else [],
        rules_applied=free_form.rules_applied if free_form else [],
        moment=Moment(answers.get(JudgeQuestion.MOMENT).choice),
        suspicious=answers.get(JudgeQuestion.AUTHENTICITY).probability(Authenticity.SUSPICIOUS)
        >= JUDGE_SUSPICIOUS_PROBABILITY,
        security_notice=answers.get(JudgeQuestion.SECURITY_NOTICE).probability(YesNo.YES)
        >= JUDGE_SECURITY_PROBABILITY,
        wait_for_run=_wait_for_run(answers, offered_runs),
        reason=_reason(answers),
        confidence=decisions_confidence,
        not_worth_probability=not_worth,
        decided_by=decided_by,
    )


def fact_key_of(report: OutboxReport) -> str:
    """Return a key naming this report's own fact: readable for the Judge to reuse, unique to the report."""
    words = f"{report.subject.label} {' '.join(facts_of(report))}"
    digest = hashlib.sha256(f"{report.subject.id}\n{words}".encode()).hexdigest()
    return f"{slugify(words, _FACT_KEY_SLUG_CHARS)}-{digest[:_FACT_KEY_DIGEST_CHARS]}".lstrip("-")


def with_fact_key(verdict: JudgeVerdict, report: OutboxReport) -> JudgeVerdict:
    """Return the verdict with a fact key: the Judge's own when it named one, else one made from the report's own words.

    The Decisions pass names no key, and a sent item without one can never be matched as told.
    """
    if verdict.same_fact_key is not None:
        return verdict
    return verdict.model_copy(update={"same_fact_key": fact_key_of(report)})
