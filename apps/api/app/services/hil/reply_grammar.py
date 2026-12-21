"""Read a reply that is only plain decisions, with no model.

The instant path (open_items.py) decides such a reply in code: "1 yes 2 no", "yes 1 and 3", and
"yes" or "no to all" while one approval is open. The gate reads a bare yes or no too. Anything else
is the chat agent's to read.
"""

from dataclasses import dataclass
import itertools
import re

from app.constants.hil import HIL_PLAIN_APPROVE_PHRASES, HIL_PLAIN_REPLY_WORDS, ApprovalDecision

_DECORATION = "*_~`.! "
_APPROVE_PHRASE = re.compile(
    r"\b(?:" + "|".join(map(re.escape, HIL_PLAIN_APPROVE_PHRASES)) + r")\b"
)
# Joiners carry no decision: "yes 1, 3", "yes 1 and 3", "yes to both", "yes #2".
_JOINER = re.compile(r"[,;&#:]|\band\b|\bto\b")
_EVERY = frozenset({"all", "both"})


def read_plain_reply(message: str) -> ApprovalDecision | None:
    """Return the decision a reply that is only a plain yes or no gives, else None."""
    return HIL_PLAIN_REPLY_WORDS.get(message.strip(_DECORATION).lower())


@dataclass(frozen=True)
class PlainDecisions:
    """A reply made only of decisions: one naming no number, or one per number the user saw."""

    every: ApprovalDecision | None = None
    numbered: tuple[tuple[int, ApprovalDecision], ...] = ()


@dataclass
class _Clause:
    decision: ApprovalDecision
    numbers: list[int]
    every: bool = False


def read_plain_decisions(message: str) -> PlainDecisions | None:
    """Return the decisions a reply made only of plain decisions gives, else None."""
    text = _APPROVE_PHRASE.sub(" yes ", message.strip(_DECORATION).lower())
    tokens = [token for token, _ in itertools.groupby(_JOINER.sub(" ", text).split())]
    if not tokens or not all(_known(token) for token in tokens):
        return None
    clauses = _numbers_first(tokens) if tokens[0].isdigit() else _decision_first(tokens)
    if clauses is None:
        return None
    if len(clauses) == 1 and not clauses[0].numbers:
        return PlainDecisions(every=clauses[0].decision)
    if any(clause.every or not clause.numbers for clause in clauses):
        return None
    numbered: dict[int, ApprovalDecision] = {}
    for clause in clauses:
        for number in clause.numbers:
            if numbered.setdefault(number, clause.decision) != clause.decision:
                return None
    return PlainDecisions(numbered=tuple(sorted(numbered.items())))


def _known(token: str) -> bool:
    return token in HIL_PLAIN_REPLY_WORDS or token in _EVERY or token.isdigit()


def _numbers_first(tokens: list[str]) -> list[_Clause] | None:
    """Read "1 yes 2 no": each decision takes the numbers just before it."""
    clauses: list[_Clause] = []
    numbers: list[int] = []
    for token in tokens:
        if token.isdigit():
            numbers.append(int(token))
        elif token in _EVERY or not numbers:
            return None
        else:
            clauses.append(_Clause(HIL_PLAIN_REPLY_WORDS[token], numbers))
            numbers = []
    return None if numbers else clauses


def _decision_first(tokens: list[str]) -> list[_Clause] | None:
    """Read "yes 1 and 3, no 2" or "yes to both": each decision takes what follows it."""
    clauses: list[_Clause] = []
    for token in tokens:
        if token in HIL_PLAIN_REPLY_WORDS:
            clauses.append(_Clause(HIL_PLAIN_REPLY_WORDS[token], []))
        elif not clauses or clauses[-1].every:
            return None
        elif token in _EVERY:
            if clauses[-1].numbers:
                return None
            clauses[-1].every = True
        else:
            clauses[-1].numbers.append(int(token))
    return clauses
