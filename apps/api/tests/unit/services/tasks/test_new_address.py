"""An address the user types for a mail that came back, looked over before GAIA sends to it."""

from unittest.mock import patch

from email_validator import EmailUndeliverableError
import pytest

from app.services.tasks import new_address
from app.services.tasks.new_address import require_reachable
from app.utils.errors import AppError

pytestmark = pytest.mark.unit

LOST = ["jonas@studio.example"]


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Which addresses the mail servers were asked about; those at typo.example take no mail."""
    seen: list[str] = []

    def validate(address: str, *, timeout: int) -> None:
        assert timeout > 0
        seen.append(address)
        if address.endswith("@typo.example"):
            raise EmailUndeliverableError("no such domain")

    monkeypatch.setattr(new_address, "validate_email", validate)
    return seen


async def test_a_good_address_and_plain_words_go_through(asked: list[str]) -> None:
    await require_reachable("jonas@nordlicht.example, or ask Mina", LOST)
    await require_reachable("Ask Mina for it", LOST)
    assert asked == ["jonas@nordlicht.example"]


@pytest.mark.parametrize(
    ("words", "said"),
    [
        ("Jonas@Studio.example", "is the one that came back"),
        ("jonas@typo.example", "typo.example doesn't take mail"),
        ("mei@fine.example and jonas@typo.example", "typo.example doesn't take mail"),
    ],
)
async def test_the_failed_one_and_one_no_mail_reaches_are_refused(
    asked: list[str], words: str, said: str
) -> None:
    with pytest.raises(AppError, match=said):
        await require_reachable(words, LOST)


async def test_a_name_server_that_says_nothing_does_not_stop_them() -> None:
    with patch.object(new_address, "validate_email", return_value=None):
        await require_reachable("jonas@slow.example", LOST)
