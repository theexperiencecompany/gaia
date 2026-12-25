"""One reading of a provider amount: minor units plus the currency they are in."""

from decimal import ROUND_HALF_UP, Decimal

from app.constants.payments import ISO_4217_DEFAULT_EXPONENT, ISO_4217_EXPONENTS


def currency_exponent(currency: str) -> int:
    """Digits after the decimal point in the currency's major unit (ISO 4217)."""
    return ISO_4217_EXPONENTS.get(currency.upper(), ISO_4217_DEFAULT_EXPONENT)


def to_major_units(amount_minor: int, currency: str) -> Decimal:
    """Convert a minor-unit amount to the currency's major unit, exactly."""
    return Decimal(amount_minor).scaleb(-currency_exponent(currency))


def milliunits_to_minor(milliunits: int, currency: str) -> int:
    """Convert Apple's thousandths of a major unit to the currency's minor unit, half up."""
    return int(
        (Decimal(milliunits).scaleb(currency_exponent(currency) - 3)).to_integral_value(
            rounding=ROUND_HALF_UP
        )
    )


def format_money(amount_minor: int, currency: str) -> str:
    """Render a minor-unit amount as its major units and code, e.g. 30.00 USD."""
    return f"{to_major_units(amount_minor, currency):.{currency_exponent(currency)}f} {currency.upper()}"


def price_label(amount_minor: int, currency: str) -> str:
    """Render a price as people write it, $30 for whole dollars, else 30.00 EUR."""
    major = to_major_units(amount_minor, currency)
    if currency.upper() == "USD" and major == major.to_integral_value():
        return f"${int(major)}"
    return format_money(amount_minor, currency)
