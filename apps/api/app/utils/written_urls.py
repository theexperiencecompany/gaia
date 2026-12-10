"""Find the web addresses written in a piece of text."""

import re

#: A web address as written in a message, up to the space or bracket after it.
_WRITTEN_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+", re.IGNORECASE)
#: What may follow a URL in a sentence without being part of it.
_SENTENCE_END = ".,;:!?"


def written_urls(text: str) -> list[str]:
    """Return every URL in text, bare or as a markdown link's destination, in order."""
    return [found.group(0).rstrip(_SENTENCE_END) for found in _WRITTEN_URL.finditer(text)]
