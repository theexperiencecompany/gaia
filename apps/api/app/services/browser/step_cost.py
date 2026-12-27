"""What a payment the browser stopped at costs, as the page says it.

The executor says which of the page's amounts is the total, what it is made of and what it is paid
with. Each of those counts only when it stands on the page, as the host read it at the stop.
"""

from collections.abc import Mapping, Sequence
import re
from typing import Final

from app.constants.browser import (
    SUBMIT_LIMIT_ARGUMENT,
    SUBMIT_PAID_WITH_ARGUMENT,
    SUBMIT_PARTS_ARGUMENT,
    SUBMIT_TOTAL_ARGUMENT,
)
from app.models.step_cost_models import StepCost
from app.utils.written_numbers import NUMBER, currency_of, is_same_number, numbers_in

_CARD_DIGITS: Final = re.compile(r"\d{4}")


def cost_on_page(args: Mapping[str, object], button: str, money: Sequence[str]) -> StepCost | None:
    """Return what the step costs; None when the total the executor names is not on the page.

    button is what the stopped step says: an amount on it is what the press takes, so it must be the total.
    """
    total = _said(args, SUBMIT_TOTAL_ARGUMENT)
    if total is None or len(_amounts(total)) != 1:
        return None
    on_button = _amounts(button)
    if not stands_in(total, [button] if on_button else money):
        return None
    parts = args.get(SUBMIT_PARTS_ARGUMENT)
    paid_with = _said(args, SUBMIT_PAID_WITH_ARGUMENT)
    return StepCost(
        total=total,
        parts=[
            part
            for part in (parts if isinstance(parts, list) else [])
            if isinstance(part, str) and stands_in(part, money)
        ],
        paid_with=paid_with if paid_with and _is_on_page(paid_with, money) else None,
        limit=_said(args, SUBMIT_LIMIT_ARGUMENT),
    )


def stands_in(said: str, money: Sequence[str]) -> bool:
    """Whether every amount said, and there is one, is on one of these lines in the same currency."""
    known = [amount for line in money for amount in _amounts(line)]
    wanted = _amounts(said)
    return bool(wanted) and all(
        any(is_same_number(amount, there) and currency == there_in for there, there_in in known)
        for amount, currency in wanted
    )


def over(total: str, limit: str) -> str | None:
    """Return by how much a total goes past a limit, written as the total is; None when it does not, or in another currency."""
    [(cost, currency)], most = _amounts(total), _amounts(limit)
    if len(most) != 1 or most[0][1] not in (currency, None) or cost <= most[0][0]:
        return None
    more = f"{cost - most[0][0]:,.2f}".removesuffix(".00")
    return NUMBER.sub(more, total, count=1)


def _amounts(text: str) -> list[tuple[float, str | None]]:
    """Return the numbers of a text that are money, each with its currency."""
    found = [(number, currency_of(text, at)) for at, number in enumerate(numbers_in(text))]
    return [(number, currency) for number, currency in found if currency is not None]


def _said(args: Mapping[str, object], argument: str) -> str | None:
    said = args.get(argument)
    return said.strip() or None if isinstance(said, str) else None


def _is_on_page(paid_with: str, lines: Sequence[str]) -> bool:
    """Whether the card named by its last digits is one the page names too; anything else is not checked by digits."""
    digits = _CARD_DIGITS.findall(paid_with)
    return bool(digits) and any(digits[-1] in line for line in lines)
