"""A browser handoff request says how the user settles it, and a sensitive step is never asked as a question."""

from pydantic import ValidationError
import pytest

from app.constants.browser import HandoffMode, SensitiveCategory
from app.schemas.browser import HandoffRequest

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "category",
    [SensitiveCategory.PAYMENT, SensitiveCategory.CREDENTIALS, SensitiveCategory.IRREVERSIBLE],
)
def test_a_sensitive_step_is_never_asked_as_a_reply(category: SensitiveCategory) -> None:
    with pytest.raises(ValidationError, match="never asked as a reply"):
        HandoffRequest(category=category, mode=HandoffMode.REPLY, reason="Pay the deposit")


def test_a_question_is_a_reply_with_no_sensitive_category() -> None:
    ask = HandoffRequest(
        category=SensitiveCategory.NONE, mode=HandoffMode.REPLY, reason="What is your phone?"
    )

    assert ask.mode is HandoffMode.REPLY
