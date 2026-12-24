"""The account token a phone attaches to an Apple purchase, naming the GAIA user who is buying.

Apple keeps the token on the purchase and every renewal and returns it signed. It must be a
UUID, and a user id is 96 bits, so the id fits inside one: nothing is stored to read it back.
"""

from typing import Final
from uuid import UUID

from shared.py.ids import is_object_id

# UUID version 8 is the custom layout; these are the 32 bits an id leaves free, fixed so a
# UUID made by anyone else does not read as a user.
_MARK: Final = "8a1a8a1a"
_SPLIT: Final = 12


def account_token(user_id: str) -> UUID:
    """Return the token that names user_id to Apple."""
    if not is_object_id(user_id):
        raise ValueError("an Apple account token needs a GAIA user id")
    return UUID(hex=user_id[:_SPLIT] + _MARK + user_id[_SPLIT:])


def user_id_of(token: UUID) -> str | None:
    """Return the user a token names, or None when GAIA did not make it."""
    if token.hex[_SPLIT : _SPLIT + len(_MARK)] != _MARK:
        return None
    return token.hex[:_SPLIT] + token.hex[_SPLIT + len(_MARK) :]
