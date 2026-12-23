"""Bearer tokens a linked phone holds: long enough to be unguessable, and told apart from a web session."""

import pytest

from app.utils.mobile_device_tokens import (
    MOBILE_DEVICE_TOKEN_PREFIX,
    hash_mobile_device_token,
    is_mobile_device_token,
    mobile_device_bearer,
    new_mobile_device_token,
)

pytestmark = pytest.mark.unit

# 32 random bytes in unpadded base64.
_SECRET_LENGTH = 43


def test_a_token_is_its_prefix_and_32_random_bytes() -> None:
    token = new_mobile_device_token()

    assert is_mobile_device_token(token)
    assert len(token.removeprefix(MOBILE_DEVICE_TOKEN_PREFIX)) == _SECRET_LENGTH
    assert token != new_mobile_device_token()


def test_the_stored_hash_is_the_sha256_of_the_token() -> None:
    assert (
        hash_mobile_device_token("gmd_example")
        == "42c5d25615487b4277a562a6d5e820404bd4b7631129cd0f57f3930c9a1ff528"
    )


def test_a_web_session_is_not_a_phone_token() -> None:
    assert not is_mobile_device_token("sealed-web-session")


@pytest.mark.parametrize(
    ("authorization", "token"),
    [
        ("Bearer gmd_a-phone", "gmd_a-phone"),
        ("Bearer sealed-web-session", None),
        ("Basic gmd_a-phone", None),
        ("", None),
        (None, None),
    ],
)
def test_only_a_bearer_header_with_a_phones_token_carries_one(
    authorization: str | None, token: str | None
) -> None:
    assert mobile_device_bearer(authorization) == token
