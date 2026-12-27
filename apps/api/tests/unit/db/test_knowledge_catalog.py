"""Chunking of the GAIA knowledge page into catalog documents."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.embeddings import Embeddings
from langgraph.store.base import PutOp, SearchItem
import pytest

from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.agents.tools.core.store import RetryingGeminiEmbeddings
from app.constants.catalog import (
    KNOWLEDGE_MIN_SECTION_CHARS,
    KNOWLEDGE_MIN_SIMILARITY,
    KNOWLEDGE_NAMESPACE,
)
from app.db.vector.catalog_store import CatalogEmbedder, WordMatch
from app.db.vector.knowledge_catalog import (
    KnowledgeChunk,
    _sections,
    chunk_markdown,
    knowledge_docs,
    search_knowledge,
    start_knowledge_search,
)
from tests.helpers import REPO_ROOT, present

_MOD = "app.db.vector.knowledge_catalog"

# The mutation lane relocates app/, so the shipped page is read from the repo, not from the constant.
SHIPPED_PAGE = REPO_ROOT / "docs" / "GAIA.md"

PAGE = """# GAIA

GAIA is a proactive personal assistant that manages your work.

## Pricing

GAIA has a free plan and a paid plan with higher limits for everyone.

### Free plan

The free plan includes a monthly allowance of messages and workflows.

## Tiny

short

#### Deep

ignored heading level with enough text to otherwise be indexed here.
"""


def test_each_section_carries_its_parent_headings() -> None:
    chunks = chunk_markdown(PAGE)

    assert [(c.level, c.section) for c in chunks] == [(1, "GAIA"), (2, "Pricing"), (3, "Free plan")]
    assert chunks[1].content.startswith("GAIA\n\nPricing\n\n")
    assert chunks[2].content.startswith("GAIA\n\nPricing\n\nFree plan\n\n")


def test_short_sections_and_deeper_headings_are_not_indexed() -> None:
    sections = {c.section for c in chunk_markdown(PAGE)}

    assert "Tiny" not in sections
    assert "Deep" not in sections


def test_the_shipped_page_yields_stably_keyed_documents() -> None:
    docs = knowledge_docs(SHIPPED_PAGE)

    assert docs
    assert {op.namespace for op in docs} == {(KNOWLEDGE_NAMESPACE,)}
    assert [op.key for op in docs] == sorted(op.key for op in docs)
    assert all(present(op.value)["content"].strip() for op in docs)


class TestSections:
    def test_text_before_the_first_heading_has_an_empty_heading(self) -> None:
        assert _sections("intro\nmore\n# A\nbody") == [("", "intro\nmore"), ("# A", "body")]

    def test_a_heading_with_no_body_is_kept_between_sections(self) -> None:
        assert _sections("# A\n# B\nx") == [("# A", ""), ("# B", "x")]

    def test_a_trailing_heading_with_no_body_is_kept(self) -> None:
        assert _sections("# A\nx\n# B") == [("# A", "x"), ("# B", "")]

    def test_a_body_keeps_its_lines_in_order(self) -> None:
        assert _sections("# A\none\ntwo") == [("# A", "one\ntwo")]

    def test_a_document_that_opens_on_a_heading_has_no_preamble_section(self) -> None:
        assert _sections("# A\nx") == [("# A", "x")]


class TestChunkMarkdown:
    def test_an_empty_section_does_not_stop_the_sections_after_it(self) -> None:
        chunks = chunk_markdown("# A\n# B\nbody of b")

        assert chunks == [KnowledgeChunk("B\n\nbody of b", "B", 1)]

    def test_a_title_keeps_leading_letters_that_are_not_hashes(self) -> None:
        chunks = chunk_markdown("#Xylophone\nsounds")

        assert [chunk.section for chunk in chunks] == ["Xylophone"]

    def test_text_before_the_first_heading_is_not_indexed(self) -> None:
        assert chunk_markdown("preamble only") == []

    def test_a_new_h1_clears_the_h2_the_next_h3_would_inherit(self) -> None:
        body = "d" * KNOWLEDGE_MIN_SECTION_CHARS
        page = f"# A\na\n## B\nb\n# C\nc\n### D\n{body}"

        by_section = {chunk.section: chunk.content for chunk in chunk_markdown(page)}

        assert by_section["D"] == f"C\n\nD\n\n{body}"

    def test_a_sibling_h2_does_not_inherit_the_h2_before_it(self) -> None:
        body = "b" * KNOWLEDGE_MIN_SECTION_CHARS

        chunks = chunk_markdown(f"# A\na\n## B\n{body}\n## C\n{body}")

        assert chunks[-1].content == f"A\n\nC\n\n{body}"

    def test_a_section_with_no_h1_above_it_carries_no_parent(self) -> None:
        assert chunk_markdown("## B\n" + "x" * 60)[0].content == "B\n\n" + "x" * 60

    def test_a_section_of_exactly_the_minimum_length_is_kept_and_one_char_less_is_not(self) -> None:
        body_for_exact = "x" * (KNOWLEDGE_MIN_SECTION_CHARS - len("T\n\n"))

        kept = chunk_markdown(f"## T\n{body_for_exact}")
        dropped = chunk_markdown(f"## T\n{body_for_exact[:-1]}")

        assert [len(chunk.content) for chunk in kept] == [KNOWLEDGE_MIN_SECTION_CHARS]
        assert dropped == []


class TestKnowledgeDocs:
    def test_each_chunk_becomes_a_document_with_its_section_level_and_indexed_content(self) -> None:
        page = MagicMock()
        page.read_text.return_value = "# A\nalpha\n## B\n" + "b" * 60

        docs = knowledge_docs(page)

        page.read_text.assert_called_once_with(encoding="utf-8")
        assert docs == [
            PutOp(
                namespace=(KNOWLEDGE_NAMESPACE,),
                key="0000",
                value={"content": "A\n\nalpha", "section": "A", "level": 1},
                index=["content"],
            ),
            PutOp(
                namespace=(KNOWLEDGE_NAMESPACE,),
                key="0001",
                value={"content": "A\n\nB\n\n" + "b" * 60, "section": "B", "level": 2},
                index=["content"],
            ),
        ]


@pytest.mark.parametrize(("model", "floor"), KNOWLEDGE_MIN_SIMILARITY.items())
async def test_only_sections_about_the_query_are_returned(model: str, floor: float) -> None:
    """Regression: the five nearest sections went into every message, whatever it was about."""
    scores = {"about": floor + 0.1, "just about": floor, "not about": floor - 0.001}
    store = MagicMock()
    store.asearch = AsyncMock(
        return_value=[
            MagicMock(value={"content": name, "section": name, "level": 1}, score=score)
            for name, score in scores.items()
        ]
    )
    embedder = CatalogEmbedder(model, MagicMock(spec=Embeddings))
    with (
        patch(f"{_MOD}.get_catalog_store", AsyncMock(return_value=store)),
        patch(f"{_MOD}.catalog_embedder", AsyncMock(return_value=embedder)),
    ):
        found = await search_knowledge("who are you?", limit=5)

    assert found == ["about", "just about"]
    store.asearch.assert_awaited_once_with((KNOWLEDGE_NAMESPACE,), query="who are you?", limit=5)


async def test_a_section_still_waiting_for_its_embedding_is_not_held_to_the_similarity_floor() -> (
    None
):
    now = datetime.now(UTC)
    waiting = WordMatch(
        namespace=(KNOWLEDGE_NAMESPACE,),
        key="0001",
        value={"content": "How memory works", "section": "Memory", "level": 2},
        created_at=now,
        updated_at=now,
        score=0.2,
    )
    store = MagicMock()
    store.asearch = AsyncMock(return_value=[waiting])
    model = next(iter(KNOWLEDGE_MIN_SIMILARITY))
    embedder = CatalogEmbedder(model, MagicMock(spec=Embeddings))
    with (
        patch(f"{_MOD}.get_catalog_store", AsyncMock(return_value=store)),
        patch(f"{_MOD}.catalog_embedder", AsyncMock(return_value=embedder)),
    ):
        found = await search_knowledge("how does your memory work?", limit=5)

    assert found == ["How memory works"]


async def test_a_section_with_no_similarity_is_never_about_the_question() -> None:
    now = datetime.now(UTC)
    unscored = SearchItem(
        namespace=(KNOWLEDGE_NAMESPACE,),
        key="0001",
        value={"content": "How memory works", "section": "Memory", "level": 2},
        created_at=now,
        updated_at=now,
        score=None,
    )
    store = MagicMock()
    store.asearch = AsyncMock(return_value=[unscored])
    embedder = CatalogEmbedder(next(iter(KNOWLEDGE_MIN_SIMILARITY)), MagicMock(spec=Embeddings))
    with (
        patch(f"{_MOD}.get_catalog_store", AsyncMock(return_value=store)),
        patch(f"{_MOD}.catalog_embedder", AsyncMock(return_value=embedder)),
    ):
        assert await search_knowledge("block an hour tomorrow", limit=5) == []


@pytest.mark.parametrize(
    ("kind", "query", "started"),
    [
        (RetryingGeminiEmbeddings, "what can you do", ["what can you do"]),
        (RetryingGeminiEmbeddings, " ", []),
        (FastEmbedEmbeddings, "what can you do", []),
    ],
    ids=["hosted", "blank", "local-model-embeds-once"],
)
async def test_only_a_hosted_search_is_started_before_it_is_asked_for(
    kind: type[Embeddings], query: str, started: list[str]
) -> None:
    embeddings = MagicMock(spec=kind, start_query=MagicMock(), aembed_query=AsyncMock())
    embedder = CatalogEmbedder("any", embeddings)
    with patch(f"{_MOD}.catalog_embedder", AsyncMock(return_value=embedder)):
        await start_knowledge_search(query)

    assert [call.args[0] for call in embeddings.start_query.call_args_list] == started
    embeddings.aembed_query.assert_not_awaited()
