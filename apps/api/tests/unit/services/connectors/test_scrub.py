"""The secret never survives into a connector call's output, in any encoding the output might carry."""

import base64
import json
import textwrap
from urllib.parse import quote

import pytest

from app.constants.connectors import CONNECTOR_REDACTION
from app.services.connectors.scrub import redact_key_shaped, scrub, secret_pattern

SECRET = "ghp_R3alS3cr3t/Token+With=Odd&Chars_0123456789"


def _scrubbed(text: str) -> str:
    return scrub(text, secret_pattern([SECRET]))


def test_the_raw_secret_is_redacted_everywhere_it_appears() -> None:
    out = _scrubbed(f"GH_TOKEN={SECRET}\nagain: {SECRET}")

    assert SECRET not in out
    assert out.count(CONNECTOR_REDACTION) == 2


def test_the_url_encoded_secret_is_redacted() -> None:
    out = _scrubbed(f"GET /api?token={quote(SECRET, safe='')}")

    assert quote(SECRET, safe="") not in out
    assert CONNECTOR_REDACTION in out


def test_the_json_escaped_secret_is_redacted() -> None:
    out = _scrubbed(json.dumps({"token": SECRET}))

    assert json.dumps(SECRET)[1:-1] not in out


def test_the_secret_inside_a_basic_auth_header_is_redacted_at_every_alignment() -> None:
    for user in ("x", "xy", "xyz"):
        header = base64.b64encode(f"{user}:{SECRET}".encode()).decode()
        out = _scrubbed(f"Authorization: Basic {header}")

        # The part of the header that encodes the secret is gone; at most a few edge characters remain.
        assert CONNECTOR_REDACTION in out
        assert header[8:-4] not in out
        assert len(out.replace(CONNECTOR_REDACTION, "")) < len("Authorization: Basic ") + 12


def test_a_base64_dump_wrapped_across_lines_is_redacted() -> None:
    wrapped = "\n".join(textwrap.wrap(base64.b64encode(SECRET.encode()).decode(), 20))

    out = _scrubbed(f"env dump:\n{wrapped}\n")

    assert CONNECTOR_REDACTION in out
    assert base64.b64encode(SECRET.encode()).decode()[:20] not in out


def test_the_raw_secret_split_by_a_line_break_is_redacted() -> None:
    out = _scrubbed(f"token: {SECRET[:20]}\n{SECRET[20:]}")

    assert SECRET[:20] not in out
    assert SECRET[20:] not in out


def test_the_hex_secret_is_redacted() -> None:
    out = _scrubbed(SECRET.encode().hex())

    assert out == CONNECTOR_REDACTION


def test_a_variant_that_extends_another_is_redacted_whole() -> None:
    # The secret's URL-encoded form starts with the raw secret, so a raw match first would leak "25".
    out = scrub("token=abcdefgh%25;", secret_pattern(["abcdefgh%"]))

    assert out == f"token={CONNECTOR_REDACTION};"


def test_output_without_the_secret_is_untouched() -> None:
    text = '{"login": "octocat", "id": 1}\nHTTP 200\n'

    assert _scrubbed(text) == text


def test_no_secret_means_no_scrubbing() -> None:
    assert secret_pattern([""]) is None
    assert scrub("anything", None) == "anything"


@pytest.mark.parametrize(
    ("run", "redacted"),
    [
        ("abcdefghijklmnopqrstuvwxyz1", True),
        ("abcdefghijklmnopqrstuvwxYz", True),
        ("abcdefghijklmnopqrstuvwxyz", False),
        ("ABCDEFGHIJKLMNOPQRSTUVWXYZ", False),
    ],
)
def test_a_long_run_is_redacted_only_when_it_has_a_digit_or_mixed_case(
    run: str, redacted: bool
) -> None:
    assert redact_key_shaped(f"see {run} end") == (
        f"see {CONNECTOR_REDACTION} end" if redacted else f"see {run} end"
    )


def test_kept_values_survive_while_the_rest_of_the_text_is_still_redacted() -> None:
    kept = "keepMeKeepMeKeepMeKeepMe1234"
    also_kept = "alsoKeepMeAlsoKeepMe5678abc"
    secret = "gho_16C7e42F292c6912E7710c838347Ae178B4a"

    out = redact_key_shaped(f"{kept} {secret} {also_kept}", keep=[kept, also_kept])

    assert out == f"{kept} {CONNECTOR_REDACTION} {also_kept}"


def test_an_unknown_token_is_redacted_but_a_kept_link_and_plain_words_are_not() -> None:
    link = "https://example.com/device/Abcdefghijklmnopqrstuvwx1234"
    text = f"open {link}\ntoken gho_16C7e42F292c6912E7710c838347Ae178B4a\nauthenticationinprogressplease"

    out = redact_key_shaped(text, keep=[link])

    assert link in out
    assert "gho_16C7e4" not in out
    assert "authenticationinprogressplease" in out
