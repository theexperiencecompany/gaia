"""Photo captions: split_for_caption, apps/api/app/utils/message_breaks.py:236.

Rule: splitting a message for a photo caption loses no word, reorders none, leaves no empty
part, and keeps every part within the limit whenever no single word is longer than the limit.
Why: platform_chat._captioned sends the first part as a Telegram/WhatsApp caption (1024
chars); a part over the limit is rejected by the platform and a dropped word changes meaning.
"""

from app.utils.message_breaks import split_for_caption


def caption_split_keeps_every_word(text: str, limit: int) -> None:
    """Check parts are non-empty, within the limit when words fit, and hold the same words in order."""
    assert 1 <= limit <= 24
    parts = split_for_caption(text, limit=limit)
    assert all(part for part in parts)
    assert " ".join(parts).split() == text.split()
    if all(len(word) <= limit for word in text.split()):
        assert all(len(part) <= limit for part in parts)
