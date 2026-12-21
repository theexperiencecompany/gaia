"""What the user told GAIA about reading one of their apps for the brief, in their own words."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import UserScopedDocument


class BriefPreferenceKind(StrEnum):
    """What a rule does to an app's reading in every brief."""

    #: Leave out what the rule names ("stop showing Vercel deploys").
    HIDE = "hide"
    #: Read only what the rule names ("only DMs from Slack").
    ONLY = "only"
    #: Also read what the rule names ("watch the Q1 sheet").
    WATCH = "watch"
    #: An open item the rule names is handled: never shown again unless it changes ("I've done the
    #: YC application").
    DISMISS = "dismiss"


class BriefAppPreferenceDocument(UserScopedDocument):
    """One rule the user set for one app's reading; a dismiss rule's words name the item."""

    integration_id: str
    kind: BriefPreferenceKind
    rule: str = Field(min_length=1, description="The user's own words")


class BriefAppPreferenceUpdate(BaseModel):
    """A rule is added or removed whole, never edited."""

    model_config = ConfigDict(extra="forbid")
