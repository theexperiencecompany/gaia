"""Provider amounts: format_money and to_major_units, apps/api/app/utils/money.py:13 and :18.

Rule: a minor-unit amount renders with exactly the ISO 4217 table's digits after the point for
its currency (2 when the table has none), whatever the code's case, and those digits read back
as the same minor units.
Why: Dodo sends minor units and lowercase codes; the subscription tool shows the price to the
user and revenue events send major units to PostHog, so a wrong exponent misprices by 10x-100x.
"""

from app.constants.payments import ISO_4217_DEFAULT_EXPONENT, ISO_4217_EXPONENTS
from app.utils.money import format_money

_CURRENCIES = (*sorted(ISO_4217_EXPONENTS), "USD", "INR", "EUR")


def formatted_amount_reads_back(amount_minor: int, currency_index: int, lower: bool) -> None:
    """Check the rendered amount has the table's digits for its code and reads back unchanged."""
    assert -(10**12) < amount_minor < 10**12
    assert 0 <= currency_index < len(_CURRENCIES)
    code = _CURRENCIES[currency_index]
    number, rendered_code = format_money(amount_minor, code.lower() if lower else code).split(" ")
    assert rendered_code == code
    whole, _, fraction = number.lstrip("-").partition(".")
    assert len(fraction) == ISO_4217_EXPONENTS.get(code, ISO_4217_DEFAULT_EXPONENT)
    assert number.startswith("-") == (amount_minor < 0)
    assert int(whole + fraction) == abs(amount_minor)
