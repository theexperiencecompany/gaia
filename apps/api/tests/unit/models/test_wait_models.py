"""A wait's announcement claim names its holder and its time together, as the table requires."""

from datetime import UTC, datetime

from pydantic import ValidationError
import pytest

from app.constants.waits import WaitCondition, WaiterKind
from app.models.wait_models import WaitDocument

pytestmark = pytest.mark.unit

CLAIMED_AT = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
WHOLE_CLAIM = "an announcement claim names both the batch holding it and since when"


def _wait(
    announcement_claimed_by: str | None = None, announcement_claimed_at: datetime | None = None
) -> WaitDocument:
    return WaitDocument(
        user_id="6812f0b3c9a14e2b7d5a91cc",
        id="6812f0b3c9a14e2b7d5a91cd",
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id="chat-1",
        subject_name="Which one?",
        waiter=WaiterKind.TODO,
        waiter_id="todo-1",
        created_at=CLAIMED_AT,
        announcement_claimed_by=announcement_claimed_by,
        announcement_claimed_at=announcement_claimed_at,
    )


class TestAnAnnouncementClaim:
    def test_a_claim_with_neither_holder_nor_time_is_no_claim(self) -> None:
        wait = _wait()

        assert (wait.announcement_claimed_by, wait.announcement_claimed_at) == (None, None)

    def test_a_claim_with_both_holder_and_time_is_kept(self) -> None:
        wait = _wait("batch-1", CLAIMED_AT)

        assert (wait.announcement_claimed_by, wait.announcement_claimed_at) == (
            "batch-1",
            CLAIMED_AT,
        )

    @pytest.mark.parametrize(
        ("holder", "since"),
        [("batch-1", None), (None, CLAIMED_AT)],
        ids=["holder-without-time", "time-without-holder"],
    )
    def test_a_half_claim_is_refused_with_the_rule_it_breaks(
        self, holder: str | None, since: datetime | None
    ) -> None:
        with pytest.raises(
            ValidationError, match=rf"Value error, {WHOLE_CLAIM} \[type=value_error"
        ):
            _wait(holder, since)

    def test_a_blank_holder_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            _wait("", CLAIMED_AT)
