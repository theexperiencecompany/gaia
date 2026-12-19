"""Repro: a message that starts with one word longer than a caption's limit yields an over-limit first caption.

Runs the REAL split_for_caption (apps/api/app/utils/message_breaks.py:236), a pure function.
Run: cd apps/api && LOG_LEVEL=ERROR uv run --frozen --group backend python ../../verification/python-protocols/awaiting_founder/telegram_caption/repro.py
"""

from app.constants.notifications import CHAT_CAPTION_MAX_CHARS
from app.utils.message_breaks import split_for_caption

parts = split_for_caption("x" * 1100 + " and the rest of the message", limit=CHAT_CAPTION_MAX_CHARS)
print(f"limit {CHAT_CAPTION_MAX_CHARS}; part lengths {[len(part) for part in parts]}")
assert all(len(part) <= CHAT_CAPTION_MAX_CHARS for part in parts), (
    "a caption part is over the limit"
)
