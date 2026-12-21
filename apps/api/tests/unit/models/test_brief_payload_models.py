"""The brief item contract: a title, at most one detail line, and exactly one of action or outcome."""

from pydantic import ValidationError
import pytest

from app.constants.briefing import (
    BRIEF_ITEM_DETAIL_MAX_CHARS,
    BRIEF_ITEM_TITLE_MAX_CHARS,
    BriefAction,
    BriefOutcome,
)
from app.models.brief_payload_models import BriefingItem


def _ask(**fields: object) -> BriefingItem:
    return BriefingItem.model_validate(
        {"text": "Acme invoice", "action": BriefAction.APPROVE, **fields}
    )


def _report(text: str = "Investor update") -> BriefingItem:
    return BriefingItem(text=text, outcome=BriefOutcome.FINISHED)


class TestTheItem:
    def test_a_title_and_detail_past_their_guidance_are_kept_whole(self) -> None:
        """Regression (Dec 16): a long title must reach the render, never cost the brief."""
        title, detail = (
            "t" * (BRIEF_ITEM_TITLE_MAX_CHARS + 4),
            "d" * (BRIEF_ITEM_DETAIL_MAX_CHARS + 4),
        )

        item = _ask(text=title, detail=detail)

        assert (item.text, item.detail) == (title, detail)

    @pytest.mark.parametrize("fields", [{"text": ""}, {"detail": ""}])
    def test_an_empty_title_or_detail_is_refused(self, fields: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            _ask(**fields)

    @pytest.mark.parametrize(
        "fields",
        [{}, {"action": BriefAction.READ, "outcome": BriefOutcome.LANDED}],
        ids=["neither", "both"],
    )
    def test_an_item_needs_exactly_one_of_action_or_outcome(
        self, fields: dict[str, object]
    ) -> None:
        with pytest.raises(ValidationError, match="exactly one of action or outcome"):
            BriefingItem.model_validate({"text": "PR #412", **fields})
