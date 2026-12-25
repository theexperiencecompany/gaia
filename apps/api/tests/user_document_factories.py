"""UserDocument sample values, apart from tests/factories.py so the conftest import chain never names the newest user models."""

from datetime import UTC, datetime

from app.config.feature_flags import FeatureFlag
from app.constants.auth import InstanceRole
from app.constants.email import EmailTopic
from app.models.first_steps_models import FirstStepsState
from app.models.hil_models import HILPreferences
from app.models.nurture_models import NurtureState
from app.models.quiet_hours_models import QuietHours
from app.models.user_models import AccountDeletionState, OnboardingSubdocument, UserDocument

_USER_SAMPLE_STAMP = datetime(2024, 5, 1, tzinfo=UTC)

# One distinct non-default sample per declared UserDocument field type, matched by
# the first type name found in the field's annotation (order matters: the nested
# models are named before the primitives their annotations also mention).
_USER_SAMPLE_BY_TYPE: tuple[tuple[str, object], ...] = (
    ("OnboardingSubdocument", OnboardingSubdocument(completed=True)),
    ("HILPreferences", HILPreferences(mode="auto", never_auto_tools=["send_email"])),
    ("NurtureState", NurtureState(completed_steps=["welcome"])),
    ("FirstStepsState", FirstStepsState(collapsed=True, collapsed_at=_USER_SAMPLE_STAMP)),
    ("AccountDeletionState", AccountDeletionState(erase_after=_USER_SAMPLE_STAMP)),
    ("QuietHours", QuietHours(enabled=True, start_hour=1, end_hour=6)),
    ("FeatureFlag", {FeatureFlag.AGENT_LAB: True}),
    ("EmailTopic", {EmailTopic.TIPS: False}),
    ("PlatformLinkRecord", {"telegram": {"id": "tg-1"}}),
    ("dict[str, datetime.datetime]", {"telegram": _USER_SAMPLE_STAMP}),
    ("dict[str, bool]", {"telegram": True}),
    ("InstanceRole", InstanceRole.ADMIN),
    ("Literal['bronze'", "gold"),
    ("Literal['SSO'", "GoogleOAuth"),
    ("datetime", _USER_SAMPLE_STAMP),
    ("bool", True),
    ("int", 3),
    ("list", ["item"]),
    ("dict", {"k": "v"}),
)


#: Fields whose stored shape is narrower than their type name says, so the type sample would not validate.
_USER_SAMPLE_BY_NAME: dict[str, object] = {
    "email": "sample@example.com",
    "chat_channel_priority": ["telegram", "slack"],
    "timezone": "Asia/Kolkata",
}


def user_document_sample_values() -> dict[str, object]:
    """Return a non-default value for every declared UserDocument field but id."""
    return {
        name: _USER_SAMPLE_BY_NAME.get(name)
        or next(
            (
                value
                for type_name, value in _USER_SAMPLE_BY_TYPE
                if type_name in str(field.annotation)
            ),
            f"{name}-value",
        )
        for name, field in UserDocument.model_fields.items()
        if name != "id"
    }
