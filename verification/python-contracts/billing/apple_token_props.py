"""The token that names a GAIA user to Apple: apps/api/app/services/payments/apple/account_token.py.

Rules: a token reads back as exactly the user it was made for, and a UUID without GAIA's mark
names nobody.
Why: the token decides whose account an Apple payment unlocks, so one misread id gives Pro to a
stranger and leaves the buyer without it.
"""

from uuid import UUID

from app.services.payments.apple.account_token import account_token, user_id_of


def token_reads_back_as_its_user(user_number: int) -> None:
    """Check every 96-bit user id survives the trip through Apple."""
    assert 0 <= user_number < 2**96
    user_id = f"{user_number:024x}"
    assert user_id_of(account_token(user_id)) == user_id


def an_unmarked_uuid_names_nobody(value: int) -> None:
    """Check a UUID names a user only when that user's own token is that UUID."""
    assert 0 <= value < 2**128
    named = user_id_of(UUID(int=value))
    assert named is None or account_token(named).int == value
