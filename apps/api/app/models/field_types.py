"""Field types that spell a stored column's CHECK, so the model refuses what the table would.

The shapes live here and the table helpers in app/db/tables/columns.py read them, so a model and
its column cannot drift apart.
"""

from collections.abc import Hashable
from datetime import date
from typing import Annotated, TypeVar

from pydantic import AfterValidator, BeforeValidator, Field, JsonValue, StringConstraints
from pydantic_core import to_jsonable_python

from app.utils.email_utils import canonical_email
from shared.py.ids import OBJECT_ID_PATTERN

#: An address with one @ and no whitespace; the app stores it lowercased (canonical_email).
EMAIL_SHAPE = "^[^@[:space:]]+@[^@[:space:]]+$"
#: "<provider>:<model>:<prompt sha256>", the name of what judges a tool.
CLASSIFIER_FINGERPRINT_SHAPE = "^[^:]+:.+:[0-9a-f]{64}$"
#: A media type (RFC 6838 type/subtype), lowercased and without parameters.
MEDIA_TYPE_SHAPE = "^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$"
#: An ISO 4217 currency code as the currency CHECK spells it.
CURRENCY_SHAPE = "^[A-Z]{3}$"

#: A colour as the app writes one, lowercase.
HEX_COLOR_SHAPE = "^#[0-9a-f]{6}$"
#: Text a column keeps only when it is not "": absent is None, never "".
NonBlankStr = Annotated[str, StringConstraints(min_length=1)]
#: An id in ObjectId format.
ObjectIdStr = Annotated[str, StringConstraints(pattern=OBJECT_ID_PATTERN.pattern)]
#: An ObjectId-format id, or "" while the repository has yet to assign one.
UnassignedObjectIdStr = Annotated[
    str, StringConstraints(pattern=f"^(?:{OBJECT_ID_PATTERN.pattern[1:-1]})?$")
]


def _left_out_if_blank(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


#: For an optional text a model fills in: it sends "" for each one it has no use for.
LEFT_OUT_IF_BLANK = BeforeValidator(_left_out_if_blank)
HexColor = Annotated[str, StringConstraints(pattern=HEX_COLOR_SHAPE)]
CurrencyCode = Annotated[str, StringConstraints(pattern=CURRENCY_SHAPE)]


def _canonical_if_text(value: object) -> object:
    return canonical_email(value) if isinstance(value, str) else value


#: An address in the one form the app stores and compares: trimmed, lowercased, one @.
StoredEmail = Annotated[
    str, BeforeValidator(_canonical_if_text), StringConstraints(pattern=EMAIL_SHAPE)
]
ClassifierFingerprint = Annotated[str, StringConstraints(pattern=CLASSIFIER_FINGERPRINT_SHAPE)]
#: A float JSON can carry: Postgres refuses NaN and infinity in a JSONB value.
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
#: Dollars, kept to a ten-billionth: one embedded query costs well under a millionth.
UsdCost = Annotated[FiniteFloat, AfterValidator(lambda amount: round(amount, 10))]
#: A probability; NaN and infinity are not probabilities and not JSON.
Probability = Annotated[float, Field(ge=0, le=1)]
#: An integer a Postgres integer column holds.
Int32 = Annotated[int, Field(ge=-(2**31), le=2**31 - 1)]
MediaType = Annotated[str, StringConstraints(pattern=MEDIA_TYPE_SHAPE)]
#: An integer a Postgres bigint column holds.
Int64 = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]


def is_iso_day(value: str) -> str:
    """Return value when it is an ISO calendar day."""
    date.fromisoformat(value)
    return value


#: A calendar day as an ISO string (2026-12-09), which a date column reads.
IsoDay = Annotated[str, AfterValidator(is_iso_day)]


def is_month_start(value: date) -> date:
    """Return value when it is the first day of its month."""
    if value.day != 1:
        raise ValueError("a month is stored as its first day")
    return value


#: A month as its first day, so the date never gives the day away.
MonthStart = Annotated[date, AfterValidator(is_month_start)]


_IdT = TypeVar("_IdT", bound=Hashable)


def first_of_each_id(ids: list[_IdT]) -> list[_IdT]:
    """Return ids with each repeat after its first dropped, in order."""
    return list(dict.fromkeys(ids))


#: Ids a child table keys one row each, in order; a repeat names a row already there.
DistinctIds = Annotated[list[str], AfterValidator(first_of_each_id)]

#: Any JSON value. What is handed in is made JSON first, a datetime as its text, as a dump would.
WireJson = Annotated[JsonValue, BeforeValidator(to_jsonable_python)]
#: A JSON object whose keys its sender owns.
WireJsonObject = Annotated[dict[str, JsonValue], BeforeValidator(to_jsonable_python)]
