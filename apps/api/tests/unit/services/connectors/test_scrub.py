"""The secret never survives into a connector call's output, in any encoding the output might carry."""

import base64
import json
import textwrap
from urllib.parse import quote

from app.constants.connectors import CONNECTOR_REDACTION
from app.services.connectors.scrub import SecretMask, StreamScrubber, redact_key_shaped
from app.utils.secret_forms import secret_variants
from app.utils.sites import PLACEHOLDER

SECRET = "ghp_R3alS3cr3t/Token+With=Odd&Chars_0123456789"


def _scrubbed(text: str) -> str:
    return SecretMask.marking([SECRET])(text)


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
    out = SecretMask.marking(["abcdefgh%"])("token=abcdefgh%25;")

    assert out == f"token={CONNECTOR_REDACTION};"


def test_output_without_the_secret_is_untouched() -> None:
    text = '{"login": "octocat", "id": 1}\nHTTP 200\n'

    assert _scrubbed(text) == text


def test_no_secret_means_no_scrubbing() -> None:
    assert SecretMask.marking([""])("anything") == "anything"
    assert SecretMask.marking([]).longest == 0
    assert SecretMask.marking([]).without_cut_tail("anything") == "anything"


def test_each_secret_gets_its_own_stand_in_and_a_kept_placeholder_stays_whole() -> None:
    mask = SecretMask(
        {"hunter2-pass": "<secret>pw</secret>", "octocat-user": "<secret>pw_username</secret>"},
        keep=PLACEHOLDER,
    )

    out = mask("user octocat-user typed hunter2-pass into <secret>hunter2-pass</secret>")

    assert out == (
        "user <secret>pw_username</secret> typed <secret>pw</secret> into "
        "<secret>hunter2-pass</secret>"
    )
    assert mask(out) == out


def test_a_typed_password_echoed_back_wrapped_across_lines_is_masked() -> None:
    password = "correct-horse-battery"
    echoed = f"You entered: {password[:9]}\n{password[9:]}"

    out = SecretMask.marking([password], "[hidden]")(echoed)

    assert out == "You entered: [hidden]"


def test_a_typed_code_redrawn_per_keystroke_leaves_no_prefix_of_three_or_more() -> None:
    code = "ABCD123"
    redrawn = "".join(f"{code[:end]}\u2588" for end in range(1, len(code) + 1))

    out = SecretMask.marking([], typed=[code])(f"Enter code: {redrawn}\nWaiting")

    assert all(code[:end] not in out for end in range(3, len(code) + 1)), out
    assert out.endswith("\nWaiting")


def test_a_tail_cut_inside_a_secret_is_dropped_and_nothing_else() -> None:
    mask = SecretMask.marking([SECRET])

    assert mask.without_cut_tail(f"page text {SECRET[:7]}") == "page text "
    assert mask.without_cut_tail("page text ends here") == "page text ends here"


def test_an_unknown_token_is_redacted_but_a_kept_link_and_plain_words_are_not() -> None:
    link = "https://example.com/device/Abcdefghijklmnopqrstuvwx1234"
    text = f"open {link}\ntoken gho_16C7e42F292c6912E7710c838347Ae178B4a\nauthenticationinprogressplease"

    out = redact_key_shaped(text, keep=[link])

    assert link in out
    assert "gho_16C7e4" not in out
    assert "authenticationinprogressplease" in out


def test_a_key_shaped_run_is_redacted_when_nothing_is_kept() -> None:
    assert redact_key_shaped("token gho_16C7e42F292c6912E7710c838347Ae178B4a ok") == (
        f"token {CONNECTOR_REDACTION} ok"
    )


def test_a_long_run_of_one_case_and_no_digits_is_a_word_not_a_key() -> None:
    lower = "authenticationinprogressplease"
    upper = "AUTHENTICATIONINPROGRESSPLEASE"

    assert redact_key_shaped(f"{lower} {upper}") == f"{lower} {upper}"


def test_a_long_run_with_digits_or_mixed_case_is_redacted() -> None:
    digits = "abcdefghijklmnopqrstuvwx1"
    mixed = "abcdefghijklmnopqrstuvwxY"

    assert redact_key_shaped(f"{digits} {mixed}") == f"{CONNECTOR_REDACTION} {CONNECTOR_REDACTION}"


def test_every_kept_string_survives_while_the_text_between_them_is_redacted() -> None:
    first = "https://example.com/device/Abcdefghijklmnopqrstuvwx1234"
    second = "https://example.com/other/Zyxwvutsrqponmlkjihgfed9876"
    leaked = "gho_16C7e42F292c6912E7710c838347Ae178B4a"

    out = redact_key_shaped(f"{first} {leaked} {second}", keep=[first, second])

    assert out == f"{first} {CONNECTOR_REDACTION} {second}"


def _streamed(chunks: list[str]) -> list[str]:
    scrubber = StreamScrubber(SecretMask.marking([SECRET]))
    return [*(scrubber.feed(chunk) for chunk in chunks), scrubber.flush()]


def test_a_secret_split_across_chunks_never_reaches_any_chunk() -> None:
    text = f"token: {SECRET} done"
    for cut in range(1, len(text)):
        out = _streamed([text[:cut], text[cut:]])
        joined = "".join(out)
        assert SECRET not in joined
        assert all(SECRET[:12] not in chunk for chunk in out)
        assert joined == f"token: {CONNECTOR_REDACTION} done"


def test_streamed_output_without_the_secret_arrives_whole_and_in_order() -> None:
    chunks = ["building\n", "step 2\n", "ok"]

    assert "".join(_streamed(chunks)) == "building\nstep 2\nok"


def test_a_scrubber_with_no_secret_holds_nothing_back() -> None:
    scrubber = StreamScrubber(SecretMask.marking([]))

    assert scrubber.feed("abc") == "abc"
    assert scrubber.flush() == ""


def test_a_secret_arriving_one_character_at_a_time_never_reaches_any_chunk() -> None:
    text = f"token: {SECRET} done"

    out = _streamed(list(text))

    assert SECRET[:6] not in "".join(out)
    assert "".join(out) == f"token: {CONNECTOR_REDACTION} done"


def test_a_secret_that_ends_where_the_held_tail_begins_is_scrubbed_at_once() -> None:
    hold = max(len(variant) for variant in secret_variants(SECRET))
    scrubber = StreamScrubber(SecretMask.marking([SECRET]))

    assert scrubber.feed(SECRET + "x" * hold) == CONNECTOR_REDACTION
    assert scrubber.flush() == "x" * hold


def test_flushing_twice_hands_back_the_held_tail_only_once() -> None:
    scrubber = StreamScrubber(SecretMask.marking([SECRET]))
    scrubber.feed("short")

    assert scrubber.flush() == "short"
    assert scrubber.flush() == ""
