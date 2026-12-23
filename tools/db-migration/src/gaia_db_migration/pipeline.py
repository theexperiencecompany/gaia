"""The one path from a stored document to the document a spec moves, shared by transfer and verify."""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

from pymongo.database import Database

from app.utils.callables import callable_name
from gaia_db_migration.references import KeyIndex, apply_references
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec, Normaliser

BATCH = 2000


@dataclass
class Prepared:
    """A spec bound to one run's source: its normalisers, the documents its dedupe keeps."""

    spec: CollectionSpec
    normalisers: tuple[Normaliser, ...]
    keep: set[object] | None
    #: The only documents to read, when a catch-up moves just the ones written since a pre-copy.
    only: frozenset[object] | None = None
    changed: Counter[str] = field(default_factory=Counter)

    def documents(self, source: Database[RawDocument]) -> Iterator[RawDocument]:
        query = dict(self.spec.selects)
        if self.only is not None:
            query["_id"] = {"$in": list(self.only)}
        yield from source[self.spec.collection].find(query, batch_size=BATCH).sort("_id", 1)

    def deduped(self, document: RawDocument) -> bool:
        """Whether dedupe drops the document: another under its key is newer."""
        return self.keep is not None and document["_id"] not in self.keep

    def normalise(self, document: RawDocument, index: KeyIndex, *, deferred: bool) -> RawDocument:
        """Apply the normalisers, then resolve references; deferred ones too when deferred is True.

        Raises Quarantined for a document a rule refuses, Superseded for one another source
        collection holds the key of.
        """
        for normaliser in self.normalisers:
            rewritten = normaliser(document)
            if rewritten != document:
                self.changed[callable_name(normaliser)] += 1
            document = rewritten
        own_tables = set(self.spec.tables)
        references = [
            r
            for r in self.spec.references
            if r.target.table not in own_tables and (deferred or r.deferred is None)
        ]
        document = apply_references(document, references, index, include_deferred=deferred)
        return document


def prepare(
    spec: CollectionSpec, source: Database[RawDocument], only: frozenset[object] | None = None
) -> Prepared:
    """Bind spec to source: build its context normaliser and find the documents its dedupe keeps."""
    normalisers = spec.normalisers
    if spec.context is not None:
        normalisers = (*normalisers, spec.context(source))
    keep: set[object] | None = None
    if spec.dedupe is not None:
        group = {key: f"${key}" for key in spec.dedupe.keys}
        pipeline: list[dict[str, object]] = [
            {"$match": dict(spec.selects)},
            {"$sort": {spec.dedupe.newest_by: -1, "_id": -1}},
            {"$group": {"_id": group, "keep": {"$first": "$_id"}}},
        ]
        keep = {
            row["keep"] for row in source[spec.collection].aggregate(pipeline, allowDiskUse=True)
        }
    return Prepared(spec=spec, normalisers=normalisers, keep=keep, only=only)
