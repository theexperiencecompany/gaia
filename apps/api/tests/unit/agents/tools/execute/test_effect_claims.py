"""doc_create_key identity derivation and keep_doc_create boundaries."""

from collections.abc import AsyncIterator
import hashlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.tools.execute.effect_claims import (
    StoredEffect,
    _doc_text,
    doc_create_key,
    keep_doc_create,
    purge_doc_create_claims,
)
from app.constants.execute import DOC_CREATE_CLAIM_TTL_SECONDS, EFFECT_RESULT_MAX_CHARS

pytestmark = pytest.mark.unit

MODULE = "app.agents.tools.execute.effect_claims"
PREFIX = "execute:doc-create:"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _key(args: dict[str, object]) -> str:
    return doc_create_key("user1", "wf1", "GOOGLEDOCS_CREATE_DOCUMENT", args)


class TestDocText:
    def test_the_first_non_empty_string_wins(self) -> None:
        assert _doc_text({"title": "First", "name": "Second"}, "title", "name") == "First"

    def test_a_non_string_value_is_skipped(self) -> None:
        assert _doc_text({"title": 123, "name": "Fallback"}, "title", "name") == "Fallback"

    def test_an_empty_string_is_skipped(self) -> None:
        assert _doc_text({"title": "", "name": "Fallback"}, "title", "name") == "Fallback"

    def test_no_matching_name_reads_empty(self) -> None:
        assert _doc_text({"other": "x"}, "title", "name") == ""


class TestDocCreateKey:
    def test_the_title_is_lowered_and_whitespace_collapsed(self) -> None:
        key = _key({"title": "  My   Big\tDoc ", "markdown_text": "body"})

        assert key == f"{PREFIX}user1:wf1:GOOGLEDOCS_CREATE_DOCUMENT::my big doc:{_digest('body')}"

    def test_the_name_arg_is_the_title_fallback(self) -> None:
        key = _key({"name": "Named Doc", "markdown_text": "body"})

        assert ":named doc:" in key

    def test_title_beats_name(self) -> None:
        key = _key({"title": "Title", "name": "Name", "markdown_text": "body"})

        assert ":title:" in key

    @pytest.mark.parametrize("field", ["markdown_text", "content", "text", "body"])
    def test_each_content_field_supplies_the_digest(self, field: str) -> None:
        key = _key({"title": "T", field: f"body-{field}"})

        assert key.endswith(f":{_digest(f'body-{field}')}")

    def test_markdown_text_beats_content(self) -> None:
        key = _key({"title": "T", "markdown_text": "md", "content": "plain"})

        assert key.endswith(f":{_digest('md')}")

    def test_a_non_string_content_field_is_skipped(self) -> None:
        key = _key({"title": "T", "markdown_text": 42, "content": "plain"})

        assert key.endswith(f":{_digest('plain')}")

    def test_no_content_field_digests_the_canonical_args(self) -> None:
        args = {"zeta": 1, "title": "T", "alpha": 2}

        key = _key(args)

        canonical = json.dumps(args, sort_keys=True).encode()
        assert key.endswith(f":{_digest(canonical.decode())}")

    def test_canonical_args_stringify_unserialisable_values(self) -> None:
        class Token:
            def __str__(self) -> str:
                return "token-1"

        key = _key({"title": "T", "ref": Token()})

        canonical = json.dumps({"title": "T", "ref": "token-1"}, sort_keys=True).encode()
        assert key.endswith(f":{_digest(canonical.decode())}")

    def test_a_non_primary_account_is_part_of_the_identity(self) -> None:
        primary = _key({"title": "T", "markdown_text": "body"})
        work = doc_create_key(
            "user1",
            "wf1",
            "GOOGLEDOCS_CREATE_DOCUMENT",
            {"title": "T", "markdown_text": "body"},
            "ca_work",
        )

        assert work != primary
        assert work == (f"{PREFIX}user1:wf1:GOOGLEDOCS_CREATE_DOCUMENT:ca_work:t:{_digest('body')}")

    def test_same_document_same_key_other_content_other_key(self) -> None:
        assert _key({"title": "T", "markdown_text": "same"}) == _key(
            {"title": "t", "markdown_text": "same"}
        )
        assert _key({"title": "T", "markdown_text": "one"}) != _key(
            {"title": "T", "markdown_text": "two"}
        )


class TestPurgeDocCreateClaims:
    async def test_only_that_integrations_primary_claims_are_deleted(self) -> None:
        primary_docs = "execute:doc-create:user1:wf1:GOOGLEDOCS_CREATE_DOCUMENT::t:abc"
        bare_primary = "execute:doc-create:user1:wf9:GOOGLEDOCS_CREATE_DOCUMENT:"
        secondary_docs = "execute:doc-create:user1:wf2:GOOGLEDOCS_CREATE_DOCUMENT:ca_1:t:def"
        other_tool = "execute:doc-create:user1:wf3:GMAIL_SEND_EMAIL::t:ghi"
        keys = [primary_docs, secondary_docs, other_tool, bare_primary]

        async def scan() -> AsyncIterator[str]:
            for key in keys:
                yield key

        client = MagicMock()
        client.scan_iter = MagicMock(return_value=scan())
        client.delete = AsyncMock()

        with patch(f"{MODULE}.redis_cache") as cache:
            cache.client = client
            await purge_doc_create_claims("user1", "google_docs")

        client.delete.assert_awaited_once_with(primary_docs, bare_primary)
        client.scan_iter.assert_called_once_with(match="execute:doc-create:user1:*")

    async def test_an_integration_without_doc_tools_purges_nothing(self) -> None:
        client = MagicMock()
        client.scan_iter = MagicMock()
        client.delete = AsyncMock()

        with patch(f"{MODULE}.redis_cache") as cache:
            cache.client = client
            await purge_doc_create_claims("user1", "gmail")

        client.delete.assert_not_awaited()
        client.scan_iter.assert_not_called()

    async def test_no_claims_means_no_delete(self) -> None:
        async def scan() -> AsyncIterator[str]:
            return
            yield  # pragma: no cover -- unreachable, keeps this an async generator

        client = MagicMock()
        client.scan_iter = MagicMock(return_value=scan())
        client.delete = AsyncMock()

        with patch(f"{MODULE}.redis_cache") as cache:
            cache.client = client
            await purge_doc_create_claims("nobody", "google_docs")

        client.delete.assert_not_awaited()


class TestKeepDocCreate:
    async def test_a_result_at_exactly_the_size_limit_is_kept(self) -> None:
        client = MagicMock()
        client.set = AsyncMock()
        base = StoredEffect(resolved_name="GOOGLEDOCS_CREATE_DOCUMENT", output="")
        pad = EFFECT_RESULT_MAX_CHARS - len(base.model_dump_json())
        effect = StoredEffect(resolved_name="GOOGLEDOCS_CREATE_DOCUMENT", output="x" * pad)
        assert len(effect.model_dump_json()) == EFFECT_RESULT_MAX_CHARS

        with patch(f"{MODULE}.redis_cache") as cache:
            cache.client = client
            await keep_doc_create("key-1", effect)

        client.set.assert_awaited_once_with(
            "key-1", effect.model_dump_json(), ex=DOC_CREATE_CLAIM_TTL_SECONDS
        )

    async def test_an_oversize_result_is_not_kept(self) -> None:
        client = MagicMock()
        client.set = AsyncMock()
        effect = StoredEffect(
            resolved_name="GOOGLEDOCS_CREATE_DOCUMENT",
            output="x" * (EFFECT_RESULT_MAX_CHARS + 1),
        )

        with patch(f"{MODULE}.redis_cache") as cache:
            cache.client = client
            await keep_doc_create("key-1", effect)

        client.set.assert_not_awaited()
