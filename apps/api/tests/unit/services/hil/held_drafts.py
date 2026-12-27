"""Give the approval code a saved draft without a mailbox behind it."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import AsyncMock, patch

from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.services.hil.held_mail import HELD_DRAFTS


@contextmanager
def drafts_read_by(reader: AsyncMock, tool: str = GMAIL_SEND_DRAFT_TOOL) -> Generator[AsyncMock]:
    """Have reader answer whenever the draft this tool sends is read."""
    with patch.dict(HELD_DRAFTS, {tool: replace(HELD_DRAFTS[tool], read=reader)}):
        yield reader
