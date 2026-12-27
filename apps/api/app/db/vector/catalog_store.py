"""The tool and trigger catalog in Postgres: a LangGraph BaseStore searched with pgvector.

Documents live under one single-segment namespace (an integration's tool space,
"subagents", "workflow_triggers") and one key, embedded under the catalog embedder's model.
Search is an exact cosine scan of one namespace. A document's content hash covers
its value and the fields embedded from it, so reconciling a catalog against what
is stored embeds only the documents that changed.
"""

import asyncio
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import re
from typing import cast, override

from langchain_core.embeddings import Embeddings
from langgraph.store.base import (
    BaseStore,
    GetOp,
    Item,
    ListNamespacesOp,
    Op,
    PutOp,
    Result,
    SearchItem,
    SearchOp,
    get_text_at_path,
    tokenize_path,
)
from sqlalchemy import CursorResult, Select, delete, literal, select, tuple_, union_all
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.agents.tools.core.store import RetryingGeminiEmbeddings
from app.constants.catalog import (
    CATALOG_EMBEDDINGS_PROVIDER,
    CATALOG_STORE_PROVIDER,
    CATALOG_WRITE_CHUNK_DOCS,
    GEMINI_EMBEDDING_MODEL,
)
from app.constants.log_tags import LogTag
from app.constants.memory import HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL
from app.core.lazy_loader import providers
from app.db.pgvector import cosine_similarity
from app.db.postgresql import get_db_session
from app.db.tables.vectors import CatalogEmbedding
from shared.py.wide_events import VectorContext, log

_COLLECTION = CatalogEmbedding.__tablename__

# A document's (namespace, key).
DocKey = tuple[str, str]


@dataclass(frozen=True)
class SyncResult:
    """What reconciling a catalog changed."""

    upserted: int
    deleted: int


def namespace_of(namespace: tuple[str, ...]) -> str:
    """Return the catalog namespace a store namespace tuple names; the catalog has no deeper levels."""
    if len(namespace) != 1:
        raise ValueError(f"catalog namespaces are one segment, got {namespace!r}")
    return namespace[0]


def _embedded_text(op: PutOp) -> str:
    """Join the index fields of a put into the text its document is embedded from."""
    if not isinstance(op.index, list) or not op.index:
        raise ValueError(f"catalog put {op.namespace!r}/{op.key!r} must name the fields to embed")
    value = op.value
    if value is None:
        raise ValueError(f"catalog put {op.namespace!r}/{op.key!r} has no value to embed")
    text = " ".join(
        part for field in op.index for part in get_text_at_path(value, tokenize_path(field))
    )
    if not text.strip():
        raise ValueError(f"catalog put {op.namespace!r}/{op.key!r} has no text in {op.index!r}")
    return text


def _words(text: str) -> set[str]:
    """Return the text's lowercase words of three letters or more, underscores splitting them."""
    return set(re.findall(r"[a-z0-9]{3,}", text.lower()))


class WordMatch(SearchItem):
    """A document found by its words while it waits to be embedded: its score is no similarity."""


@dataclass(frozen=True)
class _WaitingDoc:
    """A document not embedded yet: what a search returns for it, and the words that find it."""

    value: dict[str, object]
    words: set[str]

    @classmethod
    def of(cls, op: PutOp) -> "_WaitingDoc":
        """Read op's words; raises, like the embed would, when it names no text."""
        text = _embedded_text(op)
        value: dict[str, object] = dict(op.value or {})
        return cls(value=value, words=_words(f"{op.key} {text}"))


def content_hash(op: PutOp) -> str:
    """Hash a put's value together with the fields embedded from it."""
    payload = json.dumps({"value": op.value, "index": op.index}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _rowcount(result: object) -> int:
    if not isinstance(result, CursorResult):
        raise TypeError(f"a catalog DELETE returns a CursorResult, got {type(result).__name__}")
    return result.rowcount


@dataclass(frozen=True)
class CatalogEmbedder:
    """The embeddings the catalog is written and searched with, and the model name its rows carry."""

    model: str
    embeddings: Embeddings


async def catalog_embedder() -> CatalogEmbedder:
    """Return the catalog embedder: hosted OpenAI when enabled and configured (or under sim), Gemini with a Google key, else local fastembed."""
    embeddings = cast(Embeddings, await providers.aget(CATALOG_EMBEDDINGS_PROVIDER))
    if isinstance(embeddings, HostedEmbeddings):
        model = HOSTED_EMBEDDING_MODEL.name
    elif isinstance(embeddings, RetryingGeminiEmbeddings):
        model = GEMINI_EMBEDDING_MODEL
    else:
        model = LOCAL_EMBEDDING_MODEL.name
    return CatalogEmbedder(model, embeddings)


_BRANCH = "branch"
_SCORE = "score"


def _search_branch(
    index: int, op: SearchOp, model: str, vector: list[float]
) -> Select[tuple[int, str, dict[str, object], datetime, datetime, float]]:
    """One search's ranked page of its namespace, tagged with its place in the batch."""
    score = cosine_similarity(CatalogEmbedding.embedding, vector).label(_SCORE)
    return (
        select(
            literal(index).label(_BRANCH),
            CatalogEmbedding.key,
            CatalogEmbedding.value,
            CatalogEmbedding.created_at,
            CatalogEmbedding.updated_at,
            score,
        )
        .where(
            CatalogEmbedding.model == model,
            CatalogEmbedding.namespace == namespace_of(op.namespace_prefix),
        )
        .order_by(score.desc())
        .limit(op.limit)
        .offset(op.offset)
    )


class CatalogStore(BaseStore):
    """BaseStore over catalog_embeddings, embedding with the catalog embedder.

    A document a sync has yet to embed is found by its words, so a search never waits for a seed.
    """

    def __init__(self) -> None:
        super().__init__()
        self._unembedded: dict[DocKey, _WaitingDoc] = {}

    @override
    def batch(self, ops: Iterable[Op]) -> list[Result]:
        """Not supported: the store's engine is bound to the running event loop."""
        raise NotImplementedError("CatalogStore is async only; use abatch")

    @override
    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        """Run get and search ops, then apply the puts; list_namespaces is not supported.

        The searches run together and embed each distinct query once.
        """
        ops_list = list(ops)
        results: list[Result] = [None] * len(ops_list)
        puts: dict[DocKey, PutOp] = {}
        searches: dict[int, SearchOp] = {}
        for index, op in enumerate(ops_list):
            if isinstance(op, GetOp):
                results[index] = await self._get(op)
            elif isinstance(op, SearchOp):
                searches[index] = op
            elif isinstance(op, PutOp):
                puts[(namespace_of(op.namespace), op.key)] = op
            elif isinstance(op, ListNamespacesOp):
                raise NotImplementedError("the catalog does not list namespaces")
            else:
                raise ValueError(f"Unknown operation type: {type(op)}")
        answers = await self._search_all(list(searches.values()))
        for index, hits in zip(searches, answers, strict=True):  # pragma: no mutate — lengths match
            results[index] = hits
        await self._apply(
            upserts=[op for op in puts.values() if op.value is not None],
            deletes=[key for key, op in puts.items() if op.value is None],
        )
        return results

    async def _search_all(self, ops: Sequence[SearchOp]) -> list[list[SearchItem]]:
        """Run every search in one statement on one connection, embedding each distinct query once.

        One branch per search keeps its own ranking, limit and offset; a gather of sessions took a
        connection per namespace, so one retrieval over many integrations drained the pool.
        """
        if not ops:
            return []
        for op in ops:
            if not op.query:
                raise ValueError("a catalog search needs a query")
            if op.filter:
                raise NotImplementedError("the catalog does not filter on values")
        embedder = await catalog_embedder()
        queries = list(dict.fromkeys(cast(str, op.query) for op in ops))
        vectors = dict(
            zip(queries, await asyncio.gather(*map(embedder.embeddings.aembed_query, queries)))
        )
        branches = [
            _search_branch(index, op, embedder.model, vectors[cast(str, op.query)])
            for index, op in enumerate(ops)
        ]
        ranked = union_all(*branches).subquery()
        statement = select(ranked).order_by(ranked.c[_BRANCH], ranked.c[_SCORE].desc())
        log.set(vector=VectorContext(operation="query", collection=_COLLECTION))
        async with get_db_session() as session:
            rows = (await session.execute(statement)).all()
        log.set_ns("vector", result_count=len(rows))
        hits: list[list[SearchItem]] = [[] for _ in ops]
        for branch, key, value, created_at, updated_at, similarity in rows:
            hits[branch].append(
                SearchItem(
                    namespace=ops[branch].namespace_prefix,
                    key=key,
                    value=value,
                    created_at=created_at,
                    updated_at=updated_at,
                    score=float(similarity),
                )
            )
        return [self._with_word_matches(op, hits[branch]) for branch, op in enumerate(ops)]

    def _with_word_matches(self, op: SearchOp, found: list[SearchItem]) -> list[SearchItem]:
        """Add the documents still waiting to be embedded, scored by the share of the query's words they hold."""
        wanted = _words(cast(str, op.query))
        embedded = {hit.key for hit in found}
        now = datetime.now(UTC)
        matches = [
            WordMatch(
                namespace=op.namespace_prefix,
                key=key,
                value=doc.value,
                created_at=now,
                updated_at=now,
                score=len(shared) / len(wanted),
            )
            for (namespace, key), doc in self._unembedded.items()
            if namespace == namespace_of(op.namespace_prefix) and key not in embedded
            if (shared := wanted & doc.words)
        ]
        if not matches:
            return found
        ranked = sorted([*found, *matches], key=lambda hit: hit.score or 0.0, reverse=True)
        return ranked[: op.limit]

    async def _get(self, op: GetOp) -> Item | None:
        namespace = namespace_of(op.namespace)
        model = (await catalog_embedder()).model
        statement = select(
            CatalogEmbedding.value, CatalogEmbedding.created_at, CatalogEmbedding.updated_at
        ).where(
            CatalogEmbedding.model == model,
            CatalogEmbedding.namespace == namespace,
            CatalogEmbedding.key == op.key,
        )
        async with get_db_session() as session:
            row = (await session.execute(statement)).one_or_none()
        if row is None:
            return None
        value, created_at, updated_at = row
        return Item(
            value=value,
            key=op.key,
            namespace=op.namespace,
            created_at=created_at,
            updated_at=updated_at,
        )

    async def stored_hashes(self, namespaces: Collection[str]) -> dict[DocKey, str]:
        """Return the content hash of every document stored under the catalog model in these namespaces."""
        if not namespaces:
            return {}
        model = (await catalog_embedder()).model
        statement = select(
            CatalogEmbedding.namespace, CatalogEmbedding.key, CatalogEmbedding.content_hash
        ).where(
            CatalogEmbedding.model == model,
            CatalogEmbedding.namespace.in_(namespaces),
        )
        async with get_db_session() as session:
            rows = (await session.execute(statement)).all()
        return {(namespace, key): stored for namespace, key, stored in rows}

    async def sync(
        self,
        desired: Sequence[PutOp],
        *,
        namespaces: Collection[str],
        keep: Callable[[DocKey], bool] = lambda _: False,
    ) -> SyncResult:
        """Make the namespaces hold exactly desired, embedding only documents whose hash changed.

        A stored document absent from desired is deleted unless keep says it is
        managed elsewhere.
        """
        wanted = {(namespace_of(op.namespace), op.key): op for op in desired}
        stored = await self.stored_hashes(namespaces)
        waiting = [key for key, op in wanted.items() if stored.get(key) != content_hash(op)]
        upserts = [wanted[key] for key in waiting]
        deletes = [key for key in stored if key not in wanted and not keep(key)]
        # Left there when the embed fails, so its words still find it until the next retry.
        self._unembedded.update({key: _WaitingDoc.of(wanted[key]) for key in waiting})
        await self._apply(upserts=upserts, deletes=deletes)
        return SyncResult(upserted=len(upserts), deleted=len(deletes))

    async def delete_namespace(self, namespace: str) -> int:
        """Delete every document of a namespace under every model; return how many rows went."""
        log.set(vector=VectorContext(operation="delete", collection=_COLLECTION))
        async with get_db_session() as session:
            result = await session.execute(
                delete(CatalogEmbedding).where(CatalogEmbedding.namespace == namespace)
            )
            await session.commit()
        for key in [key for key in self._unembedded if key[0] == namespace]:
            del self._unembedded[key]
        deleted = _rowcount(result)
        log.set_ns("vector", result_count=deleted)
        return deleted

    async def _apply(self, *, upserts: Sequence[PutOp], deletes: Sequence[DocKey]) -> None:
        """Delete the keys under every model, then embed and upsert the puts one chunk at a time."""
        for key in deletes:
            self._unembedded.pop(key, None)
        if deletes:
            async with get_db_session() as session:
                await session.execute(
                    delete(CatalogEmbedding).where(
                        tuple_(CatalogEmbedding.namespace, CatalogEmbedding.key).in_(deletes)
                    )
                )
                await session.commit()
        embedder = await catalog_embedder()
        for start in range(0, len(upserts), CATALOG_WRITE_CHUNK_DOCS):
            chunk = upserts[start : start + CATALOG_WRITE_CHUNK_DOCS]
            vectors = await embedder.embeddings.aembed_documents(
                [_embedded_text(op) for op in chunk]
            )
            log.set(vector=VectorContext(operation="upsert", collection=_COLLECTION))
            statement = pg_insert(CatalogEmbedding).values(
                [
                    {
                        "namespace": namespace_of(op.namespace),
                        "key": op.key,
                        "model": embedder.model,
                        "value": op.value,
                        "content_hash": content_hash(op),
                        "embedding": vector,
                    }
                    for op, vector in zip(chunk, vectors, strict=True)
                ]
            )
            async with get_db_session() as session:
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[
                            CatalogEmbedding.namespace,
                            CatalogEmbedding.key,
                            CatalogEmbedding.model,
                        ],
                        set_={
                            "value": statement.excluded.value,
                            "content_hash": statement.excluded.content_hash,
                            "embedding": statement.excluded.embedding,
                        },
                    )
                )
                await session.commit()
            for op in chunk:
                self._unembedded.pop((namespace_of(op.namespace), op.key), None)
            log.info(
                f"{LogTag.VECTOR} catalog documents written",
                written=start + len(chunk),
                total=len(upserts),
            )


async def get_catalog_store() -> CatalogStore:
    """Return the catalog store; raises when the provider failed to start."""
    store = await providers.aget(CATALOG_STORE_PROVIDER)
    if store is None:
        raise RuntimeError("Catalog store not available")
    # providers.aget is typed Any | None; the catalog provider always builds a CatalogStore.
    return cast(CatalogStore, store)
