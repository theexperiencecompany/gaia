"""
Slack tool schemas.

Reference: node_modules/@composio/core/generated/slack.ts

Note: All Composio tool responses are wrapped in ToolExecutionResponse with
`data`, `error`, `successful` keys. These models represent the INNER data structure.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.models.wire_models import WireModel


class SlackListAllChannelsInput(WireModel):
    """Input for SLACK_LIST_ALL_CHANNELS."""

    channel_name: str | None = Field(None, description="Filter by channel name")
    cursor: str | None = Field(None, description="Pagination cursor")
    exclude_archived: bool | None = Field(None, description="Exclude archived channels")
    limit: int = Field(1, description="Limit per page (1-1000)")
    types: str | None = Field(
        None, description="Channel types (public_channel, private_channel, etc)"
    )


class SlackChannel(WireModel):
    """Slack channel model."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: str | None = None
    name: str | None = None
    created: int | None = None
    creator: str | None = None
    is_archived: bool | None = None
    is_channel: bool | None = None
    is_general: bool | None = None
    is_private: bool | None = None
    is_im: bool | None = None
    is_mpim: bool | None = None
    num_members: int | None = None


class SlackResponseMetadata(BaseModel):
    """Pagination metadata Slack attaches to a list response."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    next_cursor: object = None


class SlackListAllChannelsData(BaseModel):
    """Data inside ToolExecutionResponse.data for SLACK_LIST_ALL_CHANNELS."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    channels: list[object] = Field(default_factory=list)
    response_metadata: SlackResponseMetadata | None = None

    def get_channels(self) -> list[SlackChannel]:
        """Get channels as typed models."""
        return [SlackChannel.model_validate(c) for c in self.channels if isinstance(c, dict)]

    @property
    def next_cursor(self) -> str | None:
        """Get next cursor for pagination."""
        if self.response_metadata:
            cursor = self.response_metadata.next_cursor
            return cursor if isinstance(cursor, str) else None
        return None
