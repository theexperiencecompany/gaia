"""What goes with a mail beside its text, and which of it is only a picture the text draws, like a signature's logo."""

import re
from typing import Final
from urllib.parse import unquote

from bs4 import BeautifulSoup

#: Where HTML draws a picture that travels with the mail: src="cid:logo@acme", url(cid:logo@acme).
_DRAWS: Final = ("src", "background", "style")
_DRAWN: Final = re.compile(r"(?:^|\burl\()\s*[\"']?cid:([^\"'\s)]+)", re.IGNORECASE)
PICTURE_TYPE: Final = "image/"
#: The words of a mail, and what only holds other parts; anything else in it is something it carries.
_ITS_TEXT: Final = ("text/", "multipart/")
_ATTACHED_MAIL: Final = "message/rfc822"


def goes_with(filename: str | None, content_type: str, *, is_leaf: bool) -> bool:
    """Whether a part of a mail is something beside its text; one that came without a name is too."""
    if filename or content_type == _ATTACHED_MAIL:
        return True
    return is_leaf and not content_type.startswith(_ITS_TEXT)


def pictures_drawn(html: str) -> frozenset[str]:
    """Return the Content-ID of every picture an HTML text draws."""
    if "cid:" not in html.lower():
        return frozenset()
    said = (
        str(tag.get(attribute, ""))
        for tag in BeautifulSoup(html, "html.parser").find_all(True)
        for attribute in _DRAWS
    )
    return frozenset(unquote(id_) for value in said for id_ in _DRAWN.findall(value))


def is_drawn(content_type: str | None, content_id: str | None, drawn: frozenset[str]) -> bool:
    """Whether a part of a mail is one of the pictures its text draws; anything else is a file on it.

    What a mail app calls inline is not enough: some say so of every photo and PDF.
    """
    if not (content_type or "").startswith(PICTURE_TYPE) or content_id is None:
        return False
    return content_id.strip().strip("<>") in drawn
