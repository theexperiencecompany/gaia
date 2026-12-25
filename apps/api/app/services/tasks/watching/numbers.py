"""Numbers as people write them: which one a text says, in what currency, whatever its separators."""

import re

_SPACES = re.compile(r"\s+")
NUMBER = re.compile(r"[-+−]?(?:\d{1,3}(?:[ '’\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d[\d.,]*)(?!\d)")
#: Money written where a point groups thousands: "1.299 €" is not one euro thirty.
_POINT_GROUPS = re.compile(r"€|R\$|\bkr\b|₺|\bEUR\b|\bBRL\b", re.IGNORECASE)
_SEPARATORS = str.maketrans("", "", "'’\u00a0\u202f ")
_THOUSANDS = 3
_ENDS, _PLUS_MINUS = ".,", "+-"
_CURRENCY = re.compile(
    r"R\$|[$£€₹¥₩₽₺฿]|\b(?:USD|EUR|GBP|INR|JPY|CAD|AUD|BRL|CHF|SEK|NOK|DKK|PLN|kr|zł|Rs)\b",
    re.IGNORECASE,
)
#: One name for each currency a page may write two ways.
_SIGNS = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "₹", "RS": "₹", "JPY": "¥", "BRL": "R$"}
_IN_PIECES = re.compile(r"(?<=\d) ?([.,]) ?(?=\d{2}(?!\d))")
_SIGN_APART = re.compile(r"([$£€₹¥]) (?=\d)")
#: Two readings this close are one number, rounded differently.
_SAME_WITHIN = 1e-4
_CENT = 0.005


def tidy(text: str) -> str:
    """Join a text's words with single spaces."""
    return _SPACES.sub(" ", text).strip()


def whole_prices(text: str) -> str:
    """Put a price back together that a page draws in pieces: "$ 89 . 99" is $89.99."""
    return _SIGN_APART.sub(r"\1", _IN_PIECES.sub(r"\1", text))


def shape(text: str) -> str:
    """Return a text with its numbers left out: what stays the same while a price moves."""
    return tidy(NUMBER.sub("#", text.casefold()))


def currency_in(text: str | None) -> str | None:
    """Return the currency a text names, "$" and "USD" being one."""
    if text is None:
        return None
    found = _CURRENCY.search(text)
    if found is None:
        return None
    named = found.group().upper()
    return _SIGNS.get(named, named)


def currency_of(text: str, which: int = 0) -> str | None:
    """Return the currency one of a text's numbers is in: the one written against it.

    A line that names several, like "1 USD = 92.87 INR", has none for a number none stands against.
    """
    signs, found = list(_CURRENCY.finditer(text)), list(NUMBER.finditer(text))
    if which < len(found):
        start, end = found[which].span()
        for sign in signs:
            between = text[sign.end() : start] or text[end : sign.start()]
            if not between.strip():
                return currency_in(sign.group())
    named = {currency_in(sign.group()) for sign in signs}
    return named.pop() if len(named) == 1 else None


def numbers_in(text: str | None) -> list[float]:
    """Read every number in a text the way a person does, in order."""
    if text is None:
        return []
    return [_read(found.group(), text) for found in NUMBER.finditer(text)]


def is_same_number(one: float, other: float) -> bool:
    """Whether two readings are one number, whatever each was rounded to."""
    return abs(one - other) <= max(_CENT, abs(one) * _SAME_WITHIN)


def _read(written: str, text: str) -> float:
    """Read one written number.

    The last separator is the decimal point, unless it groups thousands: a comma before three
    digits does, a point only next to money written that way.
    """
    digits = written.translate(_SEPARATORS).rstrip(_ENDS).replace("−", "-")
    last = max(digits.rfind("."), digits.rfind(","))  # pragma: no mutate — a second one only groups
    if last == -1:
        return float(digits)
    mark, other = digits[last], "," if digits[last] == "." else "."
    after = len(digits) - last - 1
    whole = digits[:last].lstrip(_PLUS_MINUS)
    groups = digits.count(mark) > 1 or (
        after == _THOUSANDS
        and other not in digits
        and whole != "0"
        and (mark == "," or _POINT_GROUPS.search(text) is not None)
    )
    if groups:
        return float(digits.replace(mark, "").replace(other, "."))
    return float(digits.replace(other, "").replace(mark, "."))
