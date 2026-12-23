"""What a provider's refused test request tells the user, whatever shape its error body has."""

import httpx
import pytest

from app.services.providers.provider_probe_service import _wire_error_reason


@pytest.mark.parametrize("message", [404, ["bad", "key"], {"text": "bad key"}, True])
def test_an_error_message_that_is_not_text_falls_back_to_the_status(message: object) -> None:
    """It used to crash on .replace, so the setup page showed a server error."""
    response = httpx.Response(400, json={"error": {"message": message}})

    assert _wire_error_reason(response, "sk-secret") == "HTTP 400"


def test_the_providers_own_words_are_kept_with_the_key_redacted() -> None:
    response = httpx.Response(401, json={"error": {"message": "Bad key sk-secret given"}})

    assert _wire_error_reason(response, "sk-secret") == "Bad key [redacted] given"
