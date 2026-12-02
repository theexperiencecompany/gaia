"""The rate_limit_data card's payload: the limit a call ran into, rendered inline in the chat."""

from pydantic import computed_field

from app.config.rate_limits import get_feature_info
from app.schemas.common import ResponseModel


class RateLimitCardData(ResponseModel):
    """A rate, budget or cap limit; message, when set, replaces the card's generic copy."""

    feature: str
    plan_required: str | None
    reset_time: str | None
    current_plan: str
    message: str | None = None

    @computed_field  # type: ignore[prop-decorator]  # pydantic’s computed_field over @property trips mypy’s prop-decorator check
    @property
    def feature_title(self) -> str:
        """The feature as the user knows it, from the one table of feature names."""
        return get_feature_info(self.feature).title
