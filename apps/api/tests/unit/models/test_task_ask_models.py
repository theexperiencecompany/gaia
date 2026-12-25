"""What a task keeps for the user to say yes to is a mail or a result, and only a mail goes out."""

from datetime import UTC, datetime

from pydantic import ValidationError
import pytest

from app.models.task_ask_models import AskDraft, KeptAsk
from tests.helpers import value_error_match

pytestmark = pytest.mark.unit

MAIL = AskDraft(to_name="Dana Whitlock", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")
SOON = datetime(2027, 1, 4, 12, tzinfo=UTC)


def _kept(**fields: object) -> KeptAsk:
    said = {"user_id": "u", "task_id": "t", "happened": "Dana wrote.", "question": "Say yes?"}
    return KeptAsk.model_validate({**said, **fields})


@pytest.mark.parametrize(
    "fields",
    [{}, {"draft": MAIL}, {"result": "It is $19."}, {"draft": MAIL, "send_at": SOON}],
    ids=["a question", "a mail", "a result", "a mail on its way"],
)
def test_an_ask_is_one_thing(fields: dict[str, object]) -> None:
    kept = _kept(**fields)
    assert {name: getattr(kept, name) for name in fields} == fields


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        (
            {"draft": MAIL, "result": "It is $19."},
            "an ask is a mail to send or a result to read, not both",
        ),
        ({"send_at": SOON}, "only a mail can be on its way out"),
        ({"result": "It is $19.", "send_at": SOON}, "only a mail can be on its way out"),
    ],
)
def test_an_ask_that_is_two_things_is_refused(fields: dict[str, object], why: str) -> None:
    with pytest.raises(ValidationError, match=value_error_match(why)):
        _kept(**fields)
