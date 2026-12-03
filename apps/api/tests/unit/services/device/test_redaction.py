"""Unit tests for server-side OTP redaction.

The fixtures pin the two halves of the contract: messages that name a code have
their token replaced, while ordinary messages and protected shapes (phones,
dates, times, decimals, words) survive untouched even next to a keyword.
"""

import pytest

from app.services.device.redaction import (
    OTP_REDACTED_PLACEHOLDER,
    redact_device_value,
    redact_otp_text,
)

pytestmark = pytest.mark.unit

HIDDEN = OTP_REDACTED_PLACEHOLDER


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # English, digit lengths 4 / 6 / 8.
        ("Your OTP is 4829. Do not share it.", "Your OTP is [OTP hidden]. Do not share it."),
        ("GAIA: 123456 is your verification code", "GAIA: [OTP hidden] is your verification code"),
        ("Use code 12345678 to log in", "Use code [OTP hidden] to log in"),
        ("Your one-time passcode: 9876", "Your one-time passcode: [OTP hidden]"),
        ("2FA code is 5678", "2FA code is [OTP hidden]"),
        ("Your security code 445566 expires soon", "Your security code [OTP hidden] expires soon"),
        # Alphanumeric 6-8 char codes.
        ("OTP: A1B2C3", "OTP: [OTP hidden]"),
        ("mfa pin: 12A4B6", "mfa pin: [OTP hidden]"),
        ("login code ZX9K2P please", "login code [OTP hidden] please"),
        # Google and hyphenated prefixed forms.
        (
            "Your Google verification code is G-123456.",
            "Your Google verification code is [OTP hidden].",
        ),
        ("Enter code 123-456 to verify", "Enter code [OTP hidden] to verify"),
        # Hindi Devanagari.
        ("आपका ओटीपी 482910 है", "आपका ओटीपी [OTP hidden] है"),
        ("सत्यापन कोड 912345 किसी को न बताएं", "सत्यापन कोड [OTP hidden] किसी को न बताएं"),
        ("आपका पासवर्ड 7788 है", "आपका पासवर्ड [OTP hidden] है"),
        ("आपका पिन 4321 है", "आपका पिन [OTP hidden] है"),
        ("आपका ओ.टी.पी 112233 है", "आपका ओ.टी.पी [OTP hidden] है"),
        ("वन टाइम 445566 भेजा गया", "वन टाइम [OTP hidden] भेजा गया"),
        # Hinglish transliterations.
        ("satyapan kod 654321", "satyapan kod [OTP hidden]"),
        ("Apna pasward 9988 hai", "Apna pasward [OTP hidden] hai"),
        # Mixed: a real code is hidden while an adjacent amount is preserved.
        (
            "Your code is 1234 and total is Rs. 4500.00",
            "Your code is [OTP hidden] and total is Rs. 4500.00",
        ),
    ],
)
def test_redacts_keyword_bearing_codes(raw: str, expected: str) -> None:
    assert redact_otp_text(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        # No OTP keyword at all — untouched wholesale.
        "Your order #123456 shipped",
        "Meet me at 4500 Market St",
        "ZIP 560001",
        "Total Rs. 1500",
        "The quick brown fox 1234",
        "",
    ],
)
def test_messages_without_keywords_are_untouched(raw: str) -> None:
    assert redact_otp_text(raw) == raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Phone numbers, with and without a keyword.
        ("Your OTP was sent to 9876543210", "Your OTP was sent to 9876543210"),
        ("Verification code sent to +919876543210", "Verification code sent to +919876543210"),
        ("Your pin is 12345678901", "Your pin is 12345678901"),
        # ISO / slash / dotted dates.
        ("Your OTP expires on 2026-12-03", "Your OTP expires on 2026-12-03"),
        ("Verification date 12/03/2026", "Verification date 12/03/2026"),
        ("Code reviewed 03.12.2026", "Code reviewed 03.12.2026"),
        # Clock times.
        ("Your code expires at 10:30", "Your code expires at 10:30"),
        # Decimal currency amounts.
        ("Your password reset total is Rs. 4500.00", "Your password reset total is Rs. 4500.00"),
        ("Verification fee $1299.99", "Verification fee $1299.99"),
        # Pure alphabetic words that happen to sit beside a keyword.
        ("Your verification code is PENDING", "Your verification code is PENDING"),
        ("Please VERIFY your PASSWORD", "Please VERIFY your PASSWORD"),
        ("The verification is pending", "The verification is pending"),
        ("OTP", "OTP"),
    ],
)
def test_protected_shapes_survive_even_with_keywords(raw: str, expected: str) -> None:
    assert redact_otp_text(raw) == expected


def test_allow_otp_bypasses_text_redaction() -> None:
    raw = "Your OTP is 4829"

    assert redact_otp_text(raw, allow_otp=True) == raw


def test_allow_otp_returns_device_value_unmodified() -> None:
    payload = {"message": "Your OTP is 4829", "nested": [{"code": "A1B2C3"}]}

    assert redact_device_value(payload, allow_otp=True) is payload


def test_redacts_nested_dict_and_keeps_non_string_leaves() -> None:
    payload = {
        "sender": "GAIA",
        "message": "Your OTP is 4321",
        "retries": 3,
        "delivered": True,
        "note": None,
        "android": {"sms": ["Your verification code is 913579 do not share"]},
    }

    result = redact_device_value(payload)

    assert result == {
        "sender": "GAIA",
        "message": f"Your OTP is {HIDDEN}",
        "retries": 3,
        "delivered": True,
        "note": None,
        "android": {"sms": [f"Your verification code is {HIDDEN} do not share"]},
    }
    assert payload["message"] == "Your OTP is 4321"


def test_redacts_mcp_style_content_list_and_tuples() -> None:
    payload = {
        "content": [
            {"type": "text", "text": "आपका ओटीपी 482910 है"},
            ("Your code 445566", "Total Rs. 1500"),
        ],
        "isError": False,
    }

    result = redact_device_value(payload)

    assert result == {
        "content": [
            {"type": "text", "text": f"आपका ओटीपी {HIDDEN} है"},
            (f"Your code {HIDDEN}", "Total Rs. 1500"),
        ],
        "isError": False,
    }


def test_redact_device_value_leaves_plain_scalars_untouched() -> None:
    for value in (1, 2.5, True, None, b"bytes"):
        assert redact_device_value(value) == value
