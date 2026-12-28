"""Account-center workspace projections — one model per ``account/**.json`` file.

These are read-only views over Postgres truth, materialized onto JuiceFS
by :mod:`app.services.account_fs`. Deliberately curated (not raw document
dumps): provider ids and internal bookkeeping never reach the agent's workspace.
"""

from pydantic import AliasChoices, Field

from app.models.user_models import OnboardingNeed
from app.models.wire_models import WireModel
from app.schemas.usage import BudgetWindow, FeatureUsageSummary
from app.utils.timezone import ValidTimezone


class SubscriptionProjection(WireModel):
    """``account/subscription.json`` — what the user's plan looks like right now."""

    plan_type: str = Field(description="'free' or 'pro'")
    plan_name: str | None = Field(default=None, description="Plan display name; null on free")
    price: str | None = Field(
        default=None, description="Formatted recurring price, e.g. '$15.00 / month'"
    )
    status: str | None = Field(default=None, description="Provider subscription status")
    cancel_scheduled: bool = Field(
        default=False, description="True when the subscription ends at the next billing date"
    )


class UsageProjection(WireModel):
    """``account/usage.json`` — allowance consumption as percentages, never USD."""

    plan_type: str
    daily: BudgetWindow
    monthly: BudgetWindow | None = None
    per_request_token_ceiling: int
    features: dict[str, FeatureUsageSummary] = Field(default_factory=dict)


class NotificationsProjection(WireModel):
    """``account/notifications.json`` — per-channel enabled flags."""

    channels: dict[str, bool] = Field(default_factory=dict)


class PreferencesProjection(WireModel):
    """``account/preferences.json`` — persona, response style + home timezone."""

    response_style: str | None = None
    timezone: ValidTimezone | None = None
    profession: str | None = None
    needs: list[OnboardingNeed] | None = None


class CustomInstructionsProjection(WireModel):
    """``account/custom-instructions.json`` — standing instructions, null when unset."""

    instructions: str | None = None


class VoiceCatalogEntry(WireModel):
    voice_id: str
    name: str
    starred: bool = False


class VoiceCatalogProjection(WireModel):
    """``account/voices/catalog.json`` — selectable voices."""

    voices: list[VoiceCatalogEntry] = Field(default_factory=list)


class VoiceSelectedProjection(WireModel):
    """``account/voices/selected.json`` — current TTS voice; nulls mean default."""

    voice_id: str | None = None
    name: str | None = None


class LinkedAccountProjection(WireModel):
    """One account/linked-accounts/<platform>.json: whether it is linked, and to which account there."""

    platform: str
    connected: bool = False
    # The phone number on WhatsApp and iMessage, the app's own id elsewhere.
    account: str | None = Field(
        default=None, validation_alias=AliasChoices("account", "platformUserId")
    )
    # Aliases read a PlatformLinkEntry (camelCase, as stored) straight into this shape.
    connected_at: str | None = Field(
        default=None, validation_alias=AliasChoices("connected_at", "connectedAt")
    )
    username: str | None = None
    display_name: str | None = Field(
        default=None, validation_alias=AliasChoices("display_name", "displayName")
    )


__all__ = [
    "CustomInstructionsProjection",
    "LinkedAccountProjection",
    "NotificationsProjection",
    "PreferencesProjection",
    "SubscriptionProjection",
    "UsageProjection",
    "VoiceCatalogEntry",
    "VoiceCatalogProjection",
    "VoiceSelectedProjection",
]
