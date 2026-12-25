"""Each shared field type refuses what its column's CHECK or type refuses.

Found by tests/contracts/postgres/test_repository_properties.py: a model accepted a value the
table then rejected (a blank key, an out-of-range integer, a malformed address), so the write
failed in the database instead of at the model.
"""

from datetime import UTC, date, datetime
from typing import Annotated

from pydantic import BaseModel, ValidationError
import pytest

from app.models.document_models import Document
from app.models.field_types import (
    LEFT_OUT_IF_BLANK,
    ClassifierFingerprint,
    CurrencyCode,
    FiniteFloat,
    Int32,
    Int64,
    IsoDay,
    MediaType,
    MonthStart,
    NonBlankStr,
    ObjectIdStr,
    StoredEmail,
)
from app.models.trigger_configs import TRIGGER_CONFIG_CLASSES, TriggerName
from tests.helpers import value_error_match


class _Fields(BaseModel):
    """One field of each shared type, so a test names the one it exercises."""

    blank: NonBlankStr = "x"
    int32: Int32 = 0
    int64: Int64 = 0
    finite: FiniteFloat = 0.0
    currency: CurrencyCode = "USD"
    media: MediaType = "text/plain"
    fingerprint: ClassifierFingerprint = f"p:m:{'a' * 64}"
    object_id: ObjectIdStr = "6b186d3621a7b3e563cbd586"
    email: StoredEmail = "a@b.co"
    day: IsoDay = "2026-01-01"
    month: MonthStart = date(2026, 1, 1)
    trigger: TriggerName = next(iter(TRIGGER_CONFIG_CLASSES))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("blank", ""),
        ("month", date(2026, 1, 2)),
        ("int32", 2**31),
        ("int32", -(2**31) - 1),
        ("int64", 2**63),
        ("finite", float("nan")),
        ("finite", float("inf")),
        ("currency", "usd"),
        ("currency", "USDX"),
        ("media", "Text/Plain"),
        ("media", "text"),
        ("fingerprint", "provider:model:not-a-digest"),
        ("object_id", "not-an-object-id"),
        ("email", "no-at-sign"),
        ("email", "a@b@c"),
        ("day", "2026-13-45"),
        ("trigger", "no_such_trigger"),
    ],
)
def test_a_shared_field_type_refuses_what_its_column_refuses(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        _Fields.model_validate({field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("int32", 2**31 - 1),
        ("int64", 2**63 - 1),
        ("finite", 1.5),
        ("day", "2026-12-09"),
    ],
)
def test_a_shared_field_type_keeps_the_edge_of_its_range(field: str, value: object) -> None:
    assert getattr(_Fields.model_validate({field: value}), field) == value


def test_a_stored_email_is_kept_in_the_one_form_the_app_compares() -> None:
    assert _Fields(email="  Mixed@Case.COM ").email == "mixed@case.com"


def test_a_stored_document_refuses_a_time_without_a_zone() -> None:
    class Stamped(Document):
        at: datetime

    with pytest.raises(
        ValidationError, match=value_error_match("a stored timestamp must carry a time zone")
    ):
        Stamped(at=datetime(2026, 1, 1))
    assert Stamped(at=datetime(2026, 1, 1, tzinfo=UTC)).at.tzinfo is not None


def test_a_day_inside_a_month_is_refused_with_the_rule() -> None:
    with pytest.raises(
        ValidationError, match=value_error_match("a month is stored as its first day")
    ):
        _Fields(month=date(2026, 1, 2))


@pytest.mark.parametrize(
    ("sent", "read"), [("", None), ("  ", None), (None, None), ("Riverside ", "Riverside "), (3, 3)]
)
def test_a_part_left_blank_reads_as_left_out_and_anything_else_as_it_was(
    sent: object, read: object
) -> None:
    class Said(BaseModel):
        part: Annotated[str | int | None, LEFT_OUT_IF_BLANK] = None

    assert Said.model_validate({"part": sent}).part == read
