"""What a payment costs is what its page says, never what the executor alone says."""

import pytest

from app.models.step_cost_models import StepCost
from app.services.browser.step_cost import cost_on_page, over, stands_in

pytestmark = pytest.mark.unit

PAGE = [
    "Marble run $19.00",
    "Delivery $4.40",
    "Order total: $23.40",
    "Visa ending in 4410",
    "You may also like: Train set $1,299.00",
]


def _cost(
    total: str | None, button: str = 'Click "Place order"', **said: object
) -> StepCost | None:
    return cost_on_page({"total": total, **said}, button, PAGE)


def test_the_price_its_parts_and_the_card_are_kept_when_the_page_says_them() -> None:
    cost = _cost(
        "$23.40",
        parts=["$19 for the marble run", "$4.40 delivery", "$2 tax"],
        paid_with="Visa ending 4410",
        limit="$20",
    )
    assert cost == StepCost(
        total="$23.40",
        parts=["$19 for the marble run", "$4.40 delivery"],
        paid_with="Visa ending 4410",
        limit="$20",
    )


@pytest.mark.parametrize(
    "total",
    [None, "", "23.40", "$23.41", "€23.40", "$19 and $4.40", "about twenty dollars", 23.4],
)
def test_a_total_the_page_does_not_say_is_no_price(total: object) -> None:
    assert cost_on_page({"total": total}, "Click Buy", PAGE) is None


def test_the_amount_on_the_button_is_what_the_press_takes() -> None:
    assert _cost("$23.40", button='Click "Pay $23.40"') is not None
    # The cheaper amount is on the page too, but it is not what this button pays.
    assert _cost("$19.00", button='Click "Pay $23.40"') is None


def test_a_card_the_page_does_not_name_is_left_out() -> None:
    for card in ("Visa ending 9999", "PayPal", None, 4410):
        cost = _cost("$23.40", paid_with=card, parts="not a list")
        assert cost is not None
        assert (cost.paid_with, cost.parts) == (None, [])


@pytest.mark.parametrize(
    ("said", "lines", "is_there"),
    [
        ("1.299,00 €", ["Gesamt 1.299,00 €"], True),
        ("$1,299", ["Total $1,299.00"], True),
        ("USD 40", ["$40"], True),
        ("$40", ["40 people"], False),
        ("nothing", ["$40"], False),
        ("$40", [], False),
    ],
)
def test_an_amount_is_found_however_the_page_writes_it(
    said: str, lines: list[str], is_there: bool
) -> None:
    assert stands_in(said, lines) is is_there


@pytest.mark.parametrize(
    ("total", "limit", "past"),
    [
        ("$23.40", "$20", "$3.40"),
        ("$25", "$20", "$5"),
        ("$20", "$20", None),
        ("$19", "$20", None),
        ("€23.40", "$20", None),
        ("$23.40", "twenty", None),
        ("$1,320.50", "$20", "$1,300.50"),
    ],
)
def test_a_price_past_the_limit_says_by_how_much(total: str, limit: str, past: str | None) -> None:
    assert over(total, limit) == past
