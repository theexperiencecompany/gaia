"""The differential's normaliser turns each stack's own ids, tokens and clock into the same text."""

from datetime import UTC, datetime

from scripts.db_differential import Normaliser

STARTED = datetime(2026, 12, 10, 17, 0, tzinfo=UTC)


def _normaliser() -> Normaliser:
    return Normaliser({}, STARTED)


def test_a_timestamp_inside_a_string_is_run_time_volatile() -> None:
    normalise = _normaliser()

    baseline = normalise('{"created_at": "2026-12-10T17:21:48.423000Z", "title": "renew passport"}')
    candidate = normalise(
        '{"created_at": "2026-12-10T17:21:48.622822Z", "title": "renew passport"}'
    )

    assert baseline == candidate == '{"created_at": "<now Z>", "title": "renew passport"}'


def test_an_embedded_timestamp_far_from_the_run_still_compares_to_the_minute() -> None:
    assert _normaliser()("due 2027-01-20T10:00:00Z") == "due 2027-01-20T10:00 [Z]"


def test_a_dict_key_that_is_an_id_reads_as_its_token() -> None:
    normalise = _normaliser()
    normalise.remember("notification", "4a8b4ed4-ee6a-5f33-a7bc-4974dbdb32c6")

    assert normalise({"results": {"4a8b4ed4-ee6a-5f33-a7bc-4974dbdb32c6": True}}) == {
        "results": {"<notification>": True}
    }


def test_a_captured_slug_is_named_inside_a_url() -> None:
    normalise = _normaliser()
    normalise.remember("slug", "Xk2pQ9rT")

    assert normalise({"url": "http://localhost:4770/l/Xk2pQ9rT"}) == {
        "url": "<local-origin>/l/<slug>"
    }


def test_an_undashed_uuid_is_an_id() -> None:
    assert _normaliser()({"retry_target": "fb5748095be144c6a7ee351f12b69e0a"}) == {
        "retry_target": "<id>"
    }


def test_a_signed_token_compares_by_presence() -> None:
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"

    assert _normaliser()({"session_token": token}) == {"session_token": "<jwt>"}
