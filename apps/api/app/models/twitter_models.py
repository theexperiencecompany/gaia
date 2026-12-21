"""Pydantic models for Twitter custom tools."""

from pydantic import BaseModel, Field


class BatchFollowInput(BaseModel):
    """Input for batch follow operation on Twitter."""

    usernames: list[str] | None = Field(
        default=None,
        description="List of Twitter usernames to follow (without @). Either usernames or user_ids must be provided.",
        max_length=100,
    )
    user_ids: list[str] | None = Field(
        default=None,
        description="List of Twitter user IDs to follow. Either usernames or user_ids must be provided.",
        max_length=100,
    )


class BatchUnfollowInput(BaseModel):
    """Input for batch unfollow operation on Twitter. DESTRUCTIVE - requires consent."""

    usernames: list[str] | None = Field(
        default=None,
        description="List of Twitter usernames to unfollow (without @). Either usernames or user_ids must be provided.",
        max_length=100,
    )
    user_ids: list[str] | None = Field(
        default=None,
        description="List of Twitter user IDs to unfollow. Either usernames or user_ids must be provided.",
        max_length=100,
    )


class CreateThreadInput(BaseModel):
    """Input for creating a Twitter thread (multiple connected tweets)."""

    tweets: list[str] = Field(
        ...,
        description="List of tweet texts to post as a thread. Each will be posted as a reply to the previous one.",
        min_length=2,
        max_length=25,
    )
    media_ids: list[list[str] | None] | None = Field(
        default=None,
        description="Optional list of media ID arrays, one per tweet. Use TWITTER_UPLOAD_MEDIA first to get media IDs.",
    )


class SearchUsersInput(BaseModel):
    """Input for searching Twitter users by name or bio content."""

    query: str = Field(
        ...,
        description="Search query - can be a name, company, bio keywords, or partial username",
        min_length=1,
        max_length=500,
    )
    max_results: int = Field(
        default=10,
        description="Maximum number of users to return",
        ge=1,
        le=50,
    )
