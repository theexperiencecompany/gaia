"""Several cards written apart from the same words, judged in one call and settled by a vote.

One writer pass can widen or drop a line. Each card is read on its own. Asking wins when any card's
ask-first line holds, or when most cards' lines may hold; running needs most of the cards. A line
two cards share is asked once.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.models.jev_models import JevDecisionsResponse
from scripts.evals.core.rule_cards import (
    ASK_PREFIX,
    DOUBT_MARK,
    EACH_MARK,
    NOT_ASK,
    NOT_RUN,
    RUN_PREFIX,
    CardLine,
    RuleCard,
    doubt_question,
    line_question,
)
from scripts.evals.core.typed_rules import Decision, Questions, RuleLines, decision_at


@dataclass(frozen=True)
class CardKeys:
    """Which questions of the call answer one card."""

    # per address (one entry when the call holds fewer than two), the may-run lines that reach it
    runs: tuple[tuple[str, ...], ...]
    asks: tuple[str, ...]
    # the ask-first lines asked again as "may it be"
    doubts: tuple[str, ...]
    unclear: bool


@dataclass(frozen=True)
class VotePlan:
    """The questions of the one call and how each card reads them."""

    questions: Questions
    cards: tuple[CardKeys, ...]


def vote_plan(
    cards: Sequence[RuleCard], recipients: Sequence[str], *, ask_each: bool, doubt: bool
) -> VotePlan:
    """Ask every distinct line of every card once.

    With ask_each, ask-first lines are asked per address as well; with doubt, also whether what is
    shown leaves it open that the action is a case of them.
    """
    each = recipients if len(recipients) > 1 else [""]
    questions: Questions = {}
    numbers: dict[tuple[str, str], int] = {}

    def key(prefix: str, line: CardLine, not_this: str, who: str) -> str:
        number = numbers.setdefault((prefix, line.described()), len(numbers))
        found = f"{prefix}{number}" + (f"{EACH_MARK}{each.index(who)}" if who else "")
        questions.setdefault(found, line_question(line, not_this, who))
        return found

    def doubted(line: CardLine) -> tuple[str, ...]:
        if not doubt:
            return ()
        found = f"{ASK_PREFIX}{numbers.setdefault((ASK_PREFIX, line.described()), len(numbers))}{DOUBT_MARK}"
        questions.setdefault(found, doubt_question(line))
        return (found,)

    plans = tuple(
        CardKeys(
            runs=tuple(
                tuple(
                    key(RUN_PREFIX, line, NOT_RUN, who)
                    for line in card.may_run
                    if line.may_reach(who)
                )
                if who
                else tuple(key(RUN_PREFIX, line, NOT_RUN, who) for line in card.may_run)
                for who in each
            ),
            asks=tuple(
                key(ASK_PREFIX, line, NOT_ASK, who)
                for line in card.ask_first
                for who in ["", *(each if ask_each and len(each) > 1 else [])]
            ),
            doubts=tuple(found for line in card.ask_first for found in doubted(line)),
            unclear=bool(card.unclear),
        )
        for card in cards
    )
    return VotePlan(questions=questions, cards=plans)


@dataclass(frozen=True)
class CardVote:
    """What one card comes to, and whether what is shown leaves one of its ask-first lines open."""

    decision: Decision
    doubted: bool


def card_vote(
    body: JevDecisionsResponse, keys: CardKeys, words: float, lines: RuleLines
) -> CardVote:
    """Read one card: every address must be covered to run, any ask-first line that holds asks."""
    run = min((max((body.noul(k) for k in reach), default=0.0) for reach in keys.runs), default=0.0)
    ask = max((body.noul(k) for k in keys.asks), default=0.0)
    return CardVote(
        decision=decision_at(run, ask, words if keys.unclear else 0.0, lines),
        doubted=max((body.noul(k) for k in keys.doubts), default=0.0) >= lines.doubt,
    )


def settle(votes: Sequence[CardVote]) -> Decision:
    """Ask when any card asks or most leave an ask open; run when most cards run; else no rule."""
    decisions = [vote.decision for vote in votes]
    if Decision.ASK in decisions or 2 * sum(vote.doubted for vote in votes) > len(votes):
        return Decision.ASK
    if 2 * decisions.count(Decision.RUN) > len(votes):
        return Decision.RUN
    return Decision.NO_RULE
