"""Does tool and trigger retrieval rank as well on pgvector as it did on ChromaDB?

The gate for moving the discovery catalog from Chroma (Gemini embeddings on Cloud) to Postgres
(the same embedder, so only the store changes). Both arms search the same documents: the corpus is read out
of the live Chroma collections, and the new arm re-embeds it with the catalog's embedder into scratch
namespaces of catalog_embeddings, removed again at the end. Each labelled query in
data/catalog-retrieval/queries.yaml runs against both; the report gives hit-rate at 1 and k, MRR
and the top-k overlap of the two arms, and the exit code is 1 when the new arm's hit-rate at k
drops by more than --max-regression on either kind.

Not a test: it calls the real embedders and writes scratch rows to the local Postgres, so it
refuses any target but a development one. Delete it with the Chroma collections it reads.

Run (from apps/api/, Chroma populated, Postgres up, embedder keys set):

    uv run --group backend python -m scripts.evals.catalog_retrieval
    uv run --group backend python -m scripts.evals.catalog_retrieval --k 8 --max-regression 0.05
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from importlib import import_module
from pathlib import Path
import pickle  # nosec B403 - reads documents this repo's own store wrote to a service-private collection
import sys
from typing import Final, cast

from chromadb.api.models.AsyncCollection import AsyncCollection
from chromadb.api.types import Where
from langchain_core.embeddings import Embeddings
from langgraph.store.base import PutOp
from pydantic import BaseModel, Field
import yaml

from app.agents.tools.core.store import init_embeddings
from app.config.settings import settings
from app.constants.chroma import CHROMA_COLLECTION_SUFFIX, ChromaProviderKey
from app.core.lazy_loader import providers
from app.db.chroma.chromadb import ChromaClient, init_chroma
from app.db.postgresql import init_postgresql_engine
from app.db.vector.catalog_store import CatalogStore, catalog_embedder

QUERIES_PATH: Final = Path(__file__).parent / "data" / "catalog-retrieval" / "queries.yaml"
SCRATCH_PREFIX: Final = "eval-"
# How the old store serialised a value into its Chroma document, and what it called its collections.
DOCUMENT_ENCODING: Final = "latin1"
CHROMA_COLLECTIONS: Final = {
    "tool": "langgraph_tools_store" + CHROMA_COLLECTION_SUFFIX,
    "trigger": "langgraph_triggers_store" + CHROMA_COLLECTION_SUFFIX,
}
EMBEDDED_FIELD: Final = {"tool": "description", "trigger": "rich_description"}
DEFAULT_K: Final = 5
CORPUS_NAMESPACE_KEY: Final = "namespace"
# The schema bootstrap alters tables of these models, so each must be registered before it runs.
POSTGRES_MODEL_MODULES: Final = (
    "app.models.device",
    "app.models.db_oauth",
    "app.models.memory_db_models",
)


class Kind(StrEnum):
    TOOL = "tool"
    TRIGGER = "trigger"


class QueryCase(BaseModel):
    id: str
    kind: Kind
    namespace: str
    query: str
    expected: list[str] = Field(min_length=1)


@dataclass(frozen=True)
class Outcome:
    """What one arm returned for one query, best first."""

    ranked: list[str]

    def rank_of(self, expected: Iterable[str]) -> int | None:
        """The 1-based rank of the best-placed expected key, or None when none was returned."""
        wanted = set(expected)
        return next((i for i, key in enumerate(self.ranked, 1) if key in wanted), None)


@dataclass(frozen=True)
class Scored:
    case: QueryCase
    old: Outcome
    new: Outcome
    k: int

    @property
    def overlap(self) -> float:
        return len(set(self.old.ranked[: self.k]) & set(self.new.ranked[: self.k])) / self.k


Corpus = dict[str, dict[str, object]]


def load_cases(path: Path = QUERIES_PATH) -> list[QueryCase]:
    return [QueryCase.model_validate(row) for row in yaml.safe_load(path.read_text())]


def refuse_non_development_target() -> None:
    """Refuse a target that is not a local development stack: the new arm writes scratch rows."""
    if settings.ENV != "development":
        raise SystemExit(
            f"catalog_retrieval writes scratch rows; ENV={settings.ENV!r} is not development"
        )


def _namespace_filter(namespace: str) -> Where:
    return cast(Where, {CORPUS_NAMESPACE_KEY: {"$eq": namespace}})


def _key_of(chroma_id: str) -> str:
    return chroma_id.rsplit("::", 1)[-1]


async def read_corpus(collection: AsyncCollection, namespace: str) -> Corpus:
    """Read every document of one namespace out of Chroma, keyed by tool or trigger key."""
    result = await collection.get(where=_namespace_filter(namespace), include=["documents"])
    corpus: Corpus = {}
    for chroma_id, document in zip(result["ids"], result["documents"] or [], strict=True):
        # Trust boundary: this store's own pickled values, never untrusted input.
        corpus[_key_of(chroma_id)] = pickle.loads(document.encode(DOCUMENT_ENCODING))  # nosec B301
    return corpus


def validate_labels(cases: Sequence[QueryCase], corpora: Mapping[tuple[Kind, str], Corpus]) -> None:
    """Fail on every expected key the corpus lacks, all at once, so one pass fixes the labels."""
    missing = [
        f"{case.id}: {key} not in {case.kind}/{case.namespace}"
        for case in cases
        for key in case.expected
        if key not in corpora[(case.kind, case.namespace)]
    ]
    if missing:
        raise SystemExit("labelled keys missing from the corpus:\n  " + "\n  ".join(missing))


async def search_chroma(
    collection: AsyncCollection, embeddings: Embeddings, case: QueryCase, k: int
) -> Outcome:
    """Run the query the way the Chroma store did: exact namespace, cosine, best first."""
    vector = await embeddings.aembed_query(case.query)
    result = await collection.query(
        query_embeddings=[vector],  # type: ignore[arg-type]  # chromadb stubs demand ndarrays
        n_results=k,
        where=_namespace_filter(case.namespace),
        include=["distances"],
    )
    return Outcome([_key_of(chroma_id) for chroma_id in result["ids"][0]])


def scratch_namespace(namespace: str) -> str:
    return f"{SCRATCH_PREFIX}{namespace}"


def seed_ops(kind: Kind, namespace: str, corpus: Corpus) -> list[PutOp]:
    field = EMBEDDED_FIELD[kind]
    return [
        PutOp(
            namespace=(scratch_namespace(namespace),),
            key=key,
            value=value,
            index=[field],
        )
        for key, value in corpus.items()
    ]


async def search_catalog(store: CatalogStore, case: QueryCase, k: int) -> Outcome:
    hits = await store.asearch((scratch_namespace(case.namespace),), query=case.query, limit=k)
    return Outcome([hit.key for hit in hits])


def hit_rate(outcomes: Sequence[tuple[QueryCase, Outcome]], at: int) -> float:
    hits = sum(
        1 for case, outcome in outcomes if (rank := outcome.rank_of(case.expected)) and rank <= at
    )
    return hits / len(outcomes)


def mrr(outcomes: Sequence[tuple[QueryCase, Outcome]]) -> float:
    return sum(
        1 / rank for case, outcome in outcomes if (rank := outcome.rank_of(case.expected))
    ) / len(outcomes)


def _row(label: str, scored: Sequence[Scored], k: int) -> str:
    old = [(s.case, s.old) for s in scored]
    new = [(s.case, s.new) for s in scored]
    overlap = sum(s.overlap for s in scored) / len(scored)
    return (
        f"{label:<9} n={len(scored):<3} "
        f"hit@1 {hit_rate(old, 1):.2f} -> {hit_rate(new, 1):.2f}   "
        f"hit@{k} {hit_rate(old, k):.2f} -> {hit_rate(new, k):.2f}   "
        f"MRR {mrr(old):.2f} -> {mrr(new):.2f}   top-{k} overlap {overlap:.2f}"
    )


def report(scored: Sequence[Scored], k: int, model: str) -> dict[Kind, float]:
    """Print the old -> new table and the queries that moved; return new minus old hit@k per kind."""
    by_kind: dict[Kind, list[Scored]] = defaultdict(list)
    for item in scored:
        by_kind[item.case.kind].append(item)
    print(f"\nold = Chroma, new = pgvector ({model})\n")
    deltas: dict[Kind, float] = {}
    for kind, items in by_kind.items():
        print(_row(kind, items, k))
        deltas[kind] = hit_rate([(s.case, s.new) for s in items], k) - hit_rate(
            [(s.case, s.old) for s in items], k
        )
    print()
    for item in scored:
        old_rank, new_rank = (
            item.old.rank_of(item.case.expected),
            item.new.rank_of(item.case.expected),
        )
        if old_rank != new_rank:
            print(f"  {item.case.id:<22} rank {old_rank} -> {new_rank}  ({item.case.query})")
    return deltas


async def run(k: int, max_regression: float) -> int:
    refuse_non_development_target()
    cases = load_cases()
    init_chroma()
    init_embeddings()
    for module in POSTGRES_MODEL_MODULES:
        import_module(module)
    init_postgresql_engine()
    chroma = await ChromaClient.get_client()
    embeddings = cast(Embeddings, await providers.aget(ChromaProviderKey.EMBEDDINGS))
    collections = {kind: await chroma.get_collection(CHROMA_COLLECTIONS[kind]) for kind in Kind}

    corpora = {
        (kind, namespace): await read_corpus(collections[kind], namespace)
        for kind, namespace in sorted({(case.kind, case.namespace) for case in cases})
    }
    validate_labels(cases, corpora)

    store = CatalogStore()
    scratch = [scratch_namespace(namespace) for _, namespace in corpora]
    try:
        for (kind, namespace), corpus in corpora.items():
            await store.sync(
                seed_ops(kind, namespace, corpus), namespaces=[scratch_namespace(namespace)]
            )
        scored = [
            Scored(
                case,
                await search_chroma(collections[case.kind], embeddings, case, k),
                await search_catalog(store, case, k),
                k,
            )
            for case in cases
        ]
    finally:
        for namespace in scratch:
            await store.delete_namespace(namespace)

    regressions = {
        kind: delta
        for kind, delta in report(scored, k, (await catalog_embedder()).model).items()
        if -delta > max_regression
    }
    if regressions:
        print(f"\nFAIL: hit@{k} dropped beyond {max_regression:.2f}: {regressions}")
        return 1
    print(f"\nPASS: hit@{k} held within {max_regression:.2f} on every kind")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--k", type=int, default=DEFAULT_K, help="results compared per query")
    parser.add_argument(
        "--max-regression",
        type=float,
        default=0.0,
        help="largest drop in hit@k, per kind, the new arm may show before the run fails",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.k, args.max_regression)))


if __name__ == "__main__":
    main()
