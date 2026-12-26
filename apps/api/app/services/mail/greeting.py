"""Who a mail is to, by the name it greets them with."""

import re
from typing import Final

#: "Hi Rohan," at the top of a letter, in the languages GAIA writes in most.
_GREETING: Final = re.compile(
    r"\s*(?:hi|hey|hello|dear|good (?:morning|afternoon|evening)|hallo|liebe[rs]?"
    r"|guten (?:tag|morgen)|hola|bonjour|salut|cher|chère|ciao|olá|caro|cara|hej|namaste)\s+"
    r"([^\W\d_][\w'’.-]*(?: [^\W\d_][\w'’.-]*){0,2})\s*[,!.\n]",
    re.IGNORECASE,
)


def greeted_in(letter: str) -> str | None:
    """Return the name a letter greets its reader with; None when it greets nobody by name."""
    found = _GREETING.match(letter)
    if found is None:
        return None
    name = str(found[1])
    # "Hi there," and "Hello everyone," name nobody.
    return name if all(word[0].isupper() for word in name.split()) else None
