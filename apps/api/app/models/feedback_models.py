"""Pydantic models for per-message chat feedback (thumbs up / thumbs down)."""

from pydantic import BaseModel, Field


class MessageFeedbackRequest(BaseModel):
    is_positive: bool = Field(description="True for thumbs-up, False for thumbs-down.")


class MessageFeedbackResponse(BaseModel):
    """`scored=False` with a `reason` (langfuse_disabled, temporary_chat) is a successful ack."""

    status: str = "ok"
    scored: bool
    trace_id: str | None = None
    reason: str | None = None
