"""Whether mail can go where the user now sends it, asked before GAIA tries and it comes back once more."""

import asyncio
from collections.abc import Collection
from typing import Final

from email_validator import EmailNotValidError, validate_email

from app.constants.email import EMAIL_ADDRESS
from app.services.tasks.errors import rule_broken

#: A name server slower than this says nothing about the address, which then counts as good.
_ASK_FOR_SECONDS: Final = 4
_CAME_BACK: Final = "{address} is the one that came back. Is there another?"
_TAKES_NO_MAIL: Final = "{domain} doesn't take mail. Is it spelled right?"


async def require_reachable(words: str, lost: Collection[str]) -> None:
    """Raise when an address in the user's words is the one that failed, or one no mail can reach."""
    failed = {address.lower() for address in lost}
    for address in EMAIL_ADDRESS.findall(words):
        if address.lower() in failed:
            raise rule_broken(_CAME_BACK.format(address=address))
        try:
            await asyncio.to_thread(validate_email, address, timeout=_ASK_FOR_SECONDS)
        except EmailNotValidError as refused:
            domain = address.rpartition("@")[2]
            raise rule_broken(_TAKES_NO_MAIL.format(domain=domain)) from refused
