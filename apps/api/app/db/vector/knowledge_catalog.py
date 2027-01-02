"""GAIA's own knowledge base: docs/GAIA.md chunked by heading, kept in the catalog and searched with it.

The page ships in the API image and is synced at boot, so a changed page re-embeds
only its changed chunks.
"""

from dataclasses import dataclass
from pathlib import Path

from langgraph.store.base import PutOp

from app.agents.tools.core.store import RetryingGeminiEmbeddings
from app.constants.catalog import (
    GAIA_KNOWLEDGE_PATH,
    KNOWLEDGE_MIN_SECTION_CHARS,
    KNOWLEDGE_MIN_SIMILARITY,
    KNOWLEDGE_NAMESPACE,
)
from app.db.vector.catalog_seed import seed_catalog
from app.db.vector.catalog_store import (
    CatalogStore,
    WordMatch,
    catalog_embedder,
    get_catalog_store,
)


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    """One heading section with the headings above it, embedded as one document."""

    content: str
    section: str
    level: int


def _heading_level(heading: str) -> int:
    return len(heading) - len(heading.lstrip("#"))


def _sections(markdown: str) -> list[tuple[str, str]]:
    """Split markdown into (heading line, body) pairs; text before the first heading has an empty heading."""
    sections: list[tuple[str, str]] = []
    heading = ""
    body: list[str] = []
    for line in markdown.split("\n"):
        if line.strip().startswith("#"):
            if heading or body:
                sections.append((heading, "\n".join(body)))
            heading = line.strip()
            body = []
        else:
            body.append(line)
    if heading or body:
        sections.append((heading, "\n".join(body)))
    return sections


def chunk_markdown(markdown: str) -> list[KnowledgeChunk]:
    """Chunk markdown by H1, H2 and H3 sections, each carrying its parent headings for context.

    An H2 or H3 section shorter than KNOWLEDGE_MIN_SECTION_CHARS is dropped, as is anything deeper.
    """
    chunks: list[KnowledgeChunk] = []
    titles: dict[int, str] = {}
    for heading, body in _sections(markdown):
        if not body.strip():
            continue
        level = _heading_level(heading)
        title = heading.lstrip("#").strip()
        if level == 1:
            titles = {1: title}
            chunks.append(KnowledgeChunk(f"{title}\n\n{body}".strip(), title, level))
        elif level in (2, 3):
            parents = [titles[depth] for depth in sorted(titles) if depth < level]
            content = "\n\n".join(part for part in (*parents, title, body) if part).strip()
            if level == 2:
                titles[2] = title
            if len(content) >= KNOWLEDGE_MIN_SECTION_CHARS:
                chunks.append(KnowledgeChunk(content, title, level))
    return chunks


def knowledge_docs(path: Path = GAIA_KNOWLEDGE_PATH) -> list[PutOp]:
    """One catalog document per chunk of the page, keyed by its position in the page."""
    chunks = chunk_markdown(path.read_text(encoding="utf-8"))
    return [
        PutOp(
            namespace=(KNOWLEDGE_NAMESPACE,),
            key=f"{position:04d}",
            value={"content": chunk.content, "section": chunk.section, "level": chunk.level},
            index=["content"],
        )
        for position, chunk in enumerate(chunks)
    ]


async def seed_knowledge_catalog(store: CatalogStore) -> None:
    """Sync the knowledge documents with the shipped page; a missing page raises."""
    await seed_catalog(
        store, knowledge_docs(), namespaces=[KNOWLEDGE_NAMESPACE], lock_name=KNOWLEDGE_NAMESPACE
    )


async def start_knowledge_search(query: str) -> None:
    """Embed the query for search_knowledge ahead of the search, which then finds it done or under way.

    Only with the hosted model: the local one runs on our own CPU and shares nothing.
    """
    embeddings = (await catalog_embedder()).embeddings
    if query.strip() and isinstance(embeddings, RetryingGeminiEmbeddings):
        embeddings.start_query(query)


async def search_knowledge(query: str, limit: int) -> list[str]:
    """Return the knowledge chunks about the query, best first; an embed or database error raises."""
    store = await get_catalog_store()
    hits = await store.asearch((KNOWLEDGE_NAMESPACE,), query=query, limit=limit)
    floor = KNOWLEDGE_MIN_SIMILARITY[(await catalog_embedder()).model]
    return [
        KnowledgeChunk(**hit.value).content
        for hit in hits
        if isinstance(hit, WordMatch) or (hit.score or 0.0) >= floor
    ]
