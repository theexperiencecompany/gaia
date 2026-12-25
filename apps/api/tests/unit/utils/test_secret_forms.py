"""Unit tests for app.utils.secret_forms."""

import base64
from collections.abc import Callable

import pytest

from app.utils.secret_forms import secret_variants


def test_secret_variants_lists_every_text_form_of_a_six_byte_secret() -> None:
    assert secret_variants('k/ "~~') == {
        'k/ "~~',
        "k/%20%22~~",
        "k%2F%20%22~~",
        "k%2F+%22~~",
        'k/ \\"~~',
        "6b2f20227e7e",
        "6B2F20227E7E",
        "ay8gIn5+",
        "ay8gIn5-",
    }


@pytest.mark.parametrize("offset", [0, 1, 2])
@pytest.mark.parametrize("encode", [base64.b64encode, base64.urlsafe_b64encode])
def test_secret_variants_catch_the_secret_inside_a_larger_base64_blob(
    offset: int, encode: Callable[[bytes], bytes]
) -> None:
    secret = "sk-live-4f9a?~>b2"
    blob = encode(b"user:"[:offset] + secret.encode() + b"@host")

    found = [variant for variant in secret_variants(secret) if variant in blob.decode()]

    assert found


def test_secret_variants_drop_the_empty_secret() -> None:
    assert secret_variants("") == set()
