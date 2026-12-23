"""OpenAI's cache writes survive langchain-openai, in both shapes a usage block comes in."""

from langchain_openai.chat_models import base
import pytest

from app.patches import openai_cache_write_patch as patch_module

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


def test_a_library_without_the_converter_fails_the_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """Silently unpatched, every write would go back to the plain rate."""
    monkeypatch.setattr(patch_module, "_originals", {})
    monkeypatch.delattr(base, "_create_usage_metadata")

    with pytest.raises(AttributeError, match="patch is stale"):
        patch_module.apply()
