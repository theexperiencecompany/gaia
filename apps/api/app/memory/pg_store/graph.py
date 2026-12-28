"""CRUD for the entity graph: entities, memory links, and labeled edges."""

from typing import NamedTuple, cast
import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.tables.memory import MemoryEntity, MemoryEntityLink, MemoryGraphEdge, MemoryRecord
from app.memory.pg_store._session import memory_session, rowcount
from app.memory.pg_store.memories import _not_expired_clause


def _alias_match(
    name_lower: str, entity_type: str, existing: list[MemoryEntity]
) -> MemoryEntity | None:
    """Find an existing same-type entity that is the same thing under a fuller name.

    Resolves "Sam" against an existing "Sam Carter" (and vice versa) by
    whole-word token containment: one name's words are a subset of the other's.
    This collapses first-name vs full-name duplicates into one graph node. Same
    entity_type is required so a person named "Sam" never merges into a place.
    """
    tokens = set(name_lower.split())
    if not tokens:
        return None
    best: MemoryEntity | None = None
    for entity in existing:
        if entity.entity_type != entity_type:
            continue
        other = set(entity.name_lower.split())
        if other and (tokens <= other or other <= tokens):
            # Prefer the candidate that shares the most words (most specific).
            if best is None or len(other & tokens) > len(set(best.name_lower.split()) & tokens):
                best = entity
    return best


def _collapse_batch_aliases(
    to_create: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], dict[str, str]]:
    """Keep the fullest of the names one batch mentions together ("Sam", "Sam Carter"); map the rest to it."""
    survivors: list[tuple[str, str, str]] = []
    alias_to_survivor: dict[str, str] = {}
    for name, name_lower, entity_type in sorted(
        to_create, key=lambda item: len(item[0]), reverse=True
    ):
        match = _alias_match(
            name_lower,
            entity_type,
            [MemoryEntity(name_lower=snl, entity_type=setype) for _, snl, setype in survivors],
        )
        if match is not None:
            alias_to_survivor[name_lower] = match.name_lower
        else:
            survivors.append((name, name_lower, entity_type))
    return survivors, alias_to_survivor


async def upsert_entities(user_id: str, names_types: list[tuple[str, str]]) -> dict[str, uuid.UUID]:
    """Insert-or-resolve entities; return name_lower -> canonical entity id.

    Resolution order per mention: exact case-insensitive name, then an alias
    match against an existing same-type entity (first-name vs full-name), then
    create. When a fuller name arrives for an existing entity, the canonical
    name is upgraded to the fuller form so the graph shows one well-named node.
    """
    if not names_types:
        return {}

    deduped: dict[str, tuple[str, str]] = {}
    for name, entity_type in names_types:
        normalized = name.strip()
        if normalized:
            deduped.setdefault(normalized.lower(), (normalized, entity_type))

    async with memory_session() as session:
        existing = list(
            (await session.execute(select(MemoryEntity).where(MemoryEntity.user_id == user_id)))
            .scalars()
            .all()
        )
        existing_by_lower = {entity.name_lower: entity for entity in existing}

        id_map: dict[str, uuid.UUID] = {}
        to_create: list[tuple[str, str, str]] = []
        for name_lower, (name, entity_type) in deduped.items():
            exact = existing_by_lower.get(name_lower)
            if exact is not None:
                id_map[name_lower] = exact.id
                continue
            alias = _alias_match(name_lower, entity_type, existing)
            if alias is not None:
                id_map[name_lower] = alias.id
                # Upgrade to the fuller name (e.g. "Sam" -> "Sam Carter").
                if len(name) > len(alias.name):
                    alias.name = name
                    alias.name_lower = name_lower
                    existing_by_lower[name_lower] = alias
                continue
            to_create.append((name, name_lower, entity_type))

        if to_create:
            survivors, alias_to_survivor = _collapse_batch_aliases(to_create)
            await session.execute(
                pg_insert(MemoryEntity)
                .values(
                    [
                        {
                            "user_id": user_id,
                            "name": name,
                            "name_lower": name_lower,
                            "entity_type": entity_type,
                        }
                        for name, name_lower, entity_type in survivors
                    ]
                )
                .on_conflict_do_nothing(constraint="uq_memory_entities_user_name")
            )
            created = await session.execute(
                select(MemoryEntity.name_lower, MemoryEntity.id).where(
                    MemoryEntity.user_id == user_id,
                    MemoryEntity.name_lower.in_([name_lower for _, name_lower, _ in survivors]),
                )
            )
            id_map.update(created.tuples().all())
            for alias_lower, survivor_lower in alias_to_survivor.items():
                if survivor_lower in id_map:
                    id_map[alias_lower] = id_map[survivor_lower]

        await session.commit()
        return id_map


class MemoryEdge(NamedTuple):
    """A relationship one memory asserts between two entities."""

    source_id: uuid.UUID
    relationship: str
    target_id: uuid.UUID
    memory_id: uuid.UUID | None


async def link_entities(links: list[tuple[uuid.UUID, uuid.UUID]]) -> None:
    """Link memories to the entities they mention, given as (memory, entity) pairs (idempotent)."""
    if not links:
        return
    async with memory_session() as session:
        await session.execute(
            pg_insert(MemoryEntityLink)
            .values(
                [{"memory_id": memory_id, "entity_id": entity_id} for memory_id, entity_id in links]
            )
            .on_conflict_do_nothing()
        )
        await session.commit()


def _canonical_pair(source_id: uuid.UUID, target_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Return the entity pair in a stable, direction-independent order.

    The alphabetically-first UUID string becomes the first element so that
    (A→B) and (B→A) are treated as the same unordered pair.
    """
    a, b = str(source_id), str(target_id)
    return (source_id, target_id) if a <= b else (target_id, source_id)


def _dedupe_edges(edges: list[MemoryGraphEdge]) -> list[MemoryGraphEdge]:
    """Collapse edges that connect the same unordered entity pair to one — the longest-label edge.

    The unordered pair is ONLY the dedup key: the winner keeps its original
    source/target, since a relationship label is directional and swapping
    endpoints to a canonical order would invert its meaning.
    """
    best: dict[tuple[uuid.UUID, uuid.UUID], MemoryGraphEdge] = {}
    for edge in edges:
        key = _canonical_pair(edge.source_entity_id, edge.target_entity_id)
        existing = best.get(key)
        if existing is None or len(edge.relationship) > len(existing.relationship):
            best[key] = edge
    return list(best.values())


async def insert_edges(user_id: str, edges: list[MemoryEdge]) -> int:
    """Insert edges, the first of each entity pair, returning how many were actually inserted.

    Any edge whose unordered entity pair already has a live edge in the DB is
    dropped, preventing duplicate/reworded edges from accumulating.
    """
    if not edges:
        return 0

    # Deduplicate within the batch itself before touching the DB.
    seen_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    deduped_edges: list[MemoryEdge] = []
    for edge in edges:
        pair = _canonical_pair(edge.source_id, edge.target_id)
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            deduped_edges.append(edge)

    async with memory_session() as session:
        # Filtering both endpoints to the candidate entity ids (plain IN, robust
        # under asyncpg) is enough, since _canonical_pair makes the comparison
        # direction-agnostic.
        candidate_entity_ids = {
            entity_id for edge in deduped_edges for entity_id in (edge.source_id, edge.target_id)
        }
        existing_result = await session.execute(
            select(MemoryGraphEdge.source_entity_id, MemoryGraphEdge.target_entity_id).where(
                MemoryGraphEdge.user_id == user_id,
                MemoryGraphEdge.source_entity_id.in_(candidate_entity_ids),
                MemoryGraphEdge.target_entity_id.in_(candidate_entity_ids),
            )
        )
        existing_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
        for src, tgt in existing_result.all():
            existing_pairs.add(_canonical_pair(src, tgt))

        new_edges = [
            edge
            for edge in deduped_edges
            if _canonical_pair(edge.source_id, edge.target_id) not in existing_pairs
        ]
        if not new_edges:
            return 0

        result = await session.execute(
            pg_insert(MemoryGraphEdge)
            .values(
                [
                    {
                        "user_id": user_id,
                        "source_entity_id": edge.source_id,
                        "relationship": edge.relationship,
                        "target_entity_id": edge.target_id,
                        "memory_id": edge.memory_id,
                    }
                    for edge in new_edges
                ]
            )
            .on_conflict_do_nothing(constraint="uq_memory_graph_edges_triple")
        )
        await session.commit()
        return rowcount(result)


async def get_graph(
    user_id: str,
) -> tuple[list[tuple[MemoryEntity, int]], list[MemoryGraphEdge]]:
    """Return the user's graph: (entity, live-memory count) pairs and current edges.

    Restricted to facts still current (is_latest and not forgotten), so a
    superseded fact's edge doesn't linger and show a contradictory relationship.
    """
    live = (MemoryRecord.is_latest.is_(True)) & (MemoryRecord.is_forgotten.is_(False))
    async with memory_session() as session:
        entity_result = await session.execute(
            select(MemoryEntity, func.count(MemoryEntityLink.memory_id).filter(live))
            .outerjoin(MemoryEntityLink, MemoryEntityLink.entity_id == MemoryEntity.id)
            .outerjoin(MemoryRecord, MemoryRecord.id == MemoryEntityLink.memory_id)
            .where(MemoryEntity.user_id == user_id)
            .group_by(MemoryEntity.id)
            .order_by(MemoryEntity.name)
        )
        edge_result = await session.execute(
            select(MemoryGraphEdge)
            .join(MemoryRecord, MemoryRecord.id == MemoryGraphEdge.memory_id)
            .where(MemoryGraphEdge.user_id == user_id, live)
        )
        entities = cast(
            "list[tuple[MemoryEntity, int]]",
            [(entity, count) for entity, count in entity_result.all()],
        )
        raw_edges = list(edge_result.scalars().all())
        return entities, _dedupe_edges(raw_edges)


async def get_entities_by_type(user_id: str, entity_type: str) -> list[MemoryEntity]:
    """Return a user's entities of one type that still have a LIVE memory, alphabetical.

    Feeds the people.md rewrite; without the live join, entities whose every
    memory is gone stayed in the register forever.
    """
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryEntity)
            .join(MemoryEntityLink, MemoryEntityLink.entity_id == MemoryEntity.id)
            .join(MemoryRecord, MemoryRecord.id == MemoryEntityLink.memory_id)
            .where(
                MemoryEntity.user_id == user_id,
                MemoryEntity.entity_type == entity_type,
                MemoryRecord.is_latest.is_(True),
                MemoryRecord.is_forgotten.is_(False),
                _not_expired_clause(),
            )
            .distinct()
            .order_by(MemoryEntity.name)
        )
        return list(result.scalars().all())


async def get_entities_for_memories(
    memory_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[MemoryEntity]]:
    """Entities linked to each of the given memories, keyed by memory id."""
    if not memory_ids:
        return {}
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryEntityLink.memory_id, MemoryEntity)
            .join(MemoryEntity, MemoryEntity.id == MemoryEntityLink.entity_id)
            .where(MemoryEntityLink.memory_id.in_(memory_ids))
        )
        entities_by_memory: dict[uuid.UUID, list[MemoryEntity]] = {}
        for memory_id, entity in result.all():
            entities_by_memory.setdefault(memory_id, []).append(entity)
        return entities_by_memory
