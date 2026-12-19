"""Truncation: clip_text (apps/api/app/utils/general_utils.py:34) and truncate_head_tail (output_limiter.py:14).

Rules: clip_text returns text untouched when it fits, else exactly its first limit characters
plus one ellipsis; truncate_head_tail returns text untouched when it fits, else keeps the
text's start and end around a marker that names the exact bytes it dropped.
Why: tool output, HIL judge turns and trigger fields go to a model through these; a cut that
drops the start loses the error a command printed, and an unmarked cut reads as the real end.
Callers pass positive constant limits.
"""

from app.utils.general_utils import ELLIPSIS, clip_text
from app.utils.output_limiter import truncate_head_tail


def clip_keeps_the_prefix(text: str, limit: int) -> None:
    """Check a clip is the text itself, or its first limit characters marked with one ellipsis."""
    assert 1 <= limit <= 64
    clipped = clip_text(text, limit)
    if len(text) <= limit:
        assert clipped == text
    else:
        assert clipped == text[:limit] + ELLIPSIS


def head_tail_keeps_both_ends(text: str, head_bytes: int, tail_bytes: int) -> None:
    """Check that over the cap the output keeps the text's head and tail and counts the cut."""
    assert 0 <= head_bytes <= 16
    assert 0 <= tail_bytes <= 16
    encoded = text.encode("utf-8")
    result = truncate_head_tail(text, head_bytes, tail_bytes)
    if len(encoded) <= head_bytes + tail_bytes:
        assert result == text
        return
    skipped = len(encoded) - head_bytes - tail_bytes
    head = encoded[:head_bytes].decode("utf-8", errors="ignore")
    tail = encoded[len(encoded) - tail_bytes :].decode("utf-8", errors="ignore")
    assert result.startswith(head)
    assert result.endswith(tail)
    assert f"... [{skipped} bytes truncated] ..." in result
