"""Chunking of the GAIA knowledge page into catalog documents."""

from app.constants.catalog import KNOWLEDGE_NAMESPACE
from app.db.vector.knowledge_catalog import chunk_markdown, knowledge_docs
from tests.helpers import REPO_ROOT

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
    assert all(op.value["content"].strip() for op in docs)
