"""OpenAI's cache writes survive langchain-openai, in both shapes a usage block comes in."""

from langchain_openai.chat_models import base
import pytest

from app.patches import openai_cache_write_patch as patch_module


@pytest.fixture(autouse=True)
def _applied_afresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch the library's own converters again, so what runs is this patch and not the import's."""
    for name, original in patch_module._originals.items():
        monkeypatch.setattr(base, name, original)
    monkeypatch.setattr(patch_module, "_originals", {})
    patch_module.apply()


_WRITES = {
    "cached_tokens": 10,
    "cache_write_tokens": 80,
    "cache_write_tokens_details": {"ttl_30m_tokens": 50, "ttl_12h_tokens": 30},
}


@pytest.mark.regression
@pytest.mark.parametrize(
    ("converter", "usage"),
    [
        (
            "_create_usage_metadata",
            {"prompt_tokens": 100, "completion_tokens": 5, "prompt_tokens_details": _WRITES},
        ),
        (
            "_create_usage_metadata_responses",
            {"input_tokens": 100, "output_tokens": 5, "input_tokens_details": _WRITES},
        ),
    ],
    ids=["chat-completions", "responses"],
)
def test_what_was_written_to_the_cache_is_kept_with_its_lifetime(
    converter: str, usage: dict[str, object]
) -> None:
    """Dropped, a write was priced as plain input: a fifth too low on every uncached prompt."""
    metadata = getattr(base, converter)(usage)

    assert metadata["input_tokens"] == 100
    assert metadata["input_token_details"] == {
        "cache_read": 10,
        "cache_creation": 80,
        "cache_creation_12h": 30,
    }


def test_a_reply_that_reports_no_writes_is_left_as_the_library_read_it() -> None:
    usage = {"input_tokens": 100, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 7}}

    metadata = base._create_usage_metadata_responses(usage)

    assert metadata["input_token_details"] == {"cache_read": 7}


def test_writes_with_no_lifetime_are_kept_as_the_default_ones() -> None:
    usage = {
        "input_tokens": 9,
        "output_tokens": 5,
        "input_tokens_details": {"cache_write_tokens": 8},
    }

    metadata = base._create_usage_metadata_responses(usage)

    assert metadata["input_token_details"] == {"cache_creation": 8, "cache_creation_12h": 0}


def test_a_usage_block_with_no_details_is_left_alone() -> None:
    metadata = base._create_usage_metadata({"prompt_tokens": 9, "completion_tokens": 5})

    assert "cache_creation" not in metadata.get("input_token_details", {})


def test_the_service_tier_still_reaches_the_library() -> None:
    """It files a flex or priority call's counts under that tier's name."""
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 5,
        "prompt_tokens_details": _WRITES,
        "completion_tokens_details": {"reasoning_tokens": 0},
    }

    details = dict(base._create_usage_metadata(usage, "flex")["input_token_details"])

    assert (details["flex_cache_read"], details["cache_creation"]) == (10, 80)


def test_applying_twice_wraps_once() -> None:
    wrapped = base._create_usage_metadata

    patch_module.apply()

    assert base._create_usage_metadata is wrapped


def test_a_library_without_the_converter_fails_the_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """Silently unpatched, every write would go back to the plain rate."""
    monkeypatch.setattr(patch_module, "_originals", {})
    monkeypatch.delattr(base, "_create_usage_metadata")

    with pytest.raises(AttributeError, match="patch is stale"):
        patch_module.apply()
