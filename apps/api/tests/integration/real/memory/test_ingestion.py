"""Ingestion end-to-end — retain pipelines against real stores.

Extraction is canned per test (ExtractedMemoryBatch); embeddings,
reconciliation thresholds, Postgres writes, pgvector upserts and the entity
graph all run for real. Every assertion reads persisted state back out of
the stores, not just the RetainResult counters.
"""

import asyncio

from langchain_core.messages import BaseMessage
import pytest
from redis.asyncio import Redis

from app.constants.memory import CONSOLIDATION_PENDING_KEY, MemorySourceType, ReconcileOutcome
from app.memory import consolidation
from app.memory.engine import RetainResult, memory_engine
from app.memory.mappers import entry_to_note, row_to_entry
from app.memory.pg_store import journal_entries
from app.memory.schemas import ExtractedFact, ExtractedMemoryBatch
from tests.integration.real.memory.llm import (
    FactGraph,
    FakeMemoryLLM,
    human_prompt,
    make_batch,
    make_fact,
)
from tests.integration.real.memory.store import (
    count_entity_links,
    fetch_edges,
    fetch_entities,
    fetch_episode_rows,
    fetch_memory_rows,
    linked_entity_ids,
    memory_vector_ids,
    vector_matches,
)

pytestmark = pytest.mark.memory


async def _retain(
    user_id: str,
    fake_llm: FakeMemoryLLM,
    batch: ExtractedMemoryBatch,
    transcript: str = "transcript",
) -> RetainResult:
    fake_llm.respond(ExtractedMemoryBatch, batch)
    return await memory_engine.retain(
        user_id,
        [{"role": "user", "content": transcript}],
        source_type=MemorySourceType.CONVERSATION,
    )


async def test_full_retain_persists_facts_graph_and_journal(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    batch = make_batch(
        facts=[
            make_fact(
                "Arjun's girlfriend Nadia's birthday is March 12.",
                category="relationships",
                importance=0.9,
                graph=FactGraph(
                    entities=[("Arjun", "person"), ("Nadia", "person")],
                    edges=[("Arjun", "is dating", "Nadia")],
                ),
            ),
            make_fact(
                "Arjun works at TechNova as a backend engineer.",
                category="work",
                graph=FactGraph(
                    entities=[("Arjun", "person"), ("TechNova", "organization")],
                    edges=[("Arjun", "works at", "TechNova")],
                ),
            ),
            make_fact("Arjun is vegetarian.", category="food-preferences"),
        ],
        entries=["Discussed Nadia's birthday plans", "GAIA noted the dietary preference"],
    )
    result = await _retain(memory_user, fake_llm, batch)

    assert result.facts_extracted == 3
    assert result.new == 3
    assert result.duplicates == result.updated == result.extended == 0
    assert result.entities_linked == 4
    assert result.edges_added == 2
    assert result.episode_entries == 2

    rows = await fetch_memory_rows(memory_user)
    assert len(rows) == 3
    assert all(row.is_latest and row.version == 1 for row in rows)
    assert all(row.source_type == MemorySourceType.CONVERSATION.value for row in rows)
    by_content = {row.content: row for row in rows}
    assert by_content[
        "Arjun's girlfriend Nadia's birthday is March 12."
    ].importance == pytest.approx(0.9)
    assert by_content["Arjun is vegetarian."].category_path == "food-preferences"

    # Every row has a vector, and each is matchable by vector search.
    assert await memory_vector_ids(memory_user) == {row.id for row in rows}
    assert await vector_matches(memory_user, by_content["Arjun is vegetarian."].id)

    entities = await fetch_entities(memory_user)
    assert {entity.name for entity in entities} == {"Arjun", "Nadia", "TechNova"}
    assert await count_entity_links(memory_user) == 4

    edges = await fetch_edges(memory_user)
    assert {(edge.relationship) for edge in edges} == {"is dating", "works at"}
    assert all(edge.memory_id is not None for edge in edges), "edges must keep provenance"

    episodes = await fetch_episode_rows(memory_user)
    assert len(episodes) == 1
    assert [entry["text"] for entry in journal_entries(episodes[0])] == [
        "Discussed Nadia's birthday plans",
        "GAIA noted the dietary preference",
    ]


@pytest.mark.regression
async def test_a_fact_dated_without_a_timezone_is_stored_with_the_rest_of_its_batch(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    dated = ExtractedFact.model_validate(
        make_fact("Arjun flies to Lisbon on January 9, 2027.").model_dump()
        | {"occurred_start": "2027-01-09T00:00:00"}
    )

    await _retain(memory_user, fake_llm, make_batch([dated, make_fact("Arjun is vegetarian.")]))

    rows = {row.content: row for row in await fetch_memory_rows(memory_user)}
    assert set(rows) == {"Arjun flies to Lisbon on January 9, 2027.", "Arjun is vegetarian."}
    assert "[occurred 2027-01-09]" in entry_to_note(
        row_to_entry(rows["Arjun flies to Lisbon on January 9, 2027."], [])
    )


async def test_entities_dedupe_case_insensitively_across_retains(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    await _retain(
        memory_user,
        fake_llm,
        make_batch(
            [
                make_fact(
                    "Arjun's girlfriend Nadia's birthday is March 12.",
                    category="relationships",
                    graph=FactGraph(entities=[("Nadia", "person")]),
                )
            ]
        ),
    )
    await _retain(
        memory_user,
        fake_llm,
        make_batch(
            [
                make_fact(
                    "nadia is allergic to shellfish.",
                    category="relationships",
                    graph=FactGraph(entities=[("nadia", "person")]),
                )
            ]
        ),
    )

    entities = await fetch_entities(memory_user)
    assert len(entities) == 1, f"case variants must collapse: {[e.name for e in entities]}"
    assert entities[0].name == "Nadia", "first-seen casing must be kept"

    rows = await fetch_memory_rows(memory_user)
    for row in rows:
        assert await linked_entity_ids(row.id) == {entities[0].id}, (
            "both memories must link to the single canonical entity"
        )


async def test_edges_are_idempotent_across_repeat_retains(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    edge = [("Arjun", "is dating", "Nadia")]
    entities = [("Arjun", "person"), ("Nadia", "person")]
    first = await _retain(
        memory_user,
        fake_llm,
        make_batch(
            [
                make_fact(
                    "Arjun is dating Nadia.",
                    category="relationships",
                    graph=FactGraph(entities=entities, edges=edge),
                )
            ]
        ),
    )
    assert first.edges_added == 1

    second = await _retain(
        memory_user,
        fake_llm,
        make_batch(
            [
                make_fact(
                    "Arjun booked a table at Burma Burma for Friday evening.",
                    category="food-preferences",
                    graph=FactGraph(entities=entities, edges=edge),
                )
            ]
        ),
    )
    assert second.edges_added == 0, "repeated triple must hit the unique constraint"

    edges = await fetch_edges(memory_user)
    assert len(edges) == 1, f"duplicate edge rows persisted: {len(edges)}"


async def test_retain_with_zero_facts_and_entries_is_a_clean_noop(
    memory_user: str, fake_llm: FakeMemoryLLM, real_redis: Redis
) -> None:
    result = await _retain(memory_user, fake_llm, make_batch())

    assert result.facts_extracted == 0
    assert result.new == result.updated == result.extended == result.duplicates == 0
    assert result.episode_entries == 0

    assert await fetch_memory_rows(memory_user) == []
    assert await fetch_entities(memory_user) == []
    assert await fetch_episode_rows(memory_user) == []
    assert await memory_vector_ids(memory_user) == set()
    assert memory_user not in consolidation._waiters, "no-op must not schedule consolidation"
    pending = await real_redis.get(CONSOLIDATION_PENDING_KEY.format(user_id=memory_user))
    assert pending is None


async def test_retain_single_duplicate_collapses_to_existing_memory(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    first = await memory_engine.retain_single(
        memory_user,
        "Arjun is vegetarian.",
        category_path="food-preferences",
        source_type=MemorySourceType.MANUAL,
    )
    second = await memory_engine.retain_single(
        memory_user,
        "Arjun is vegetarian.",
        category_path="food-preferences",
        source_type=MemorySourceType.MANUAL,
    )
    assert first.outcome is ReconcileOutcome.NEW
    assert second.outcome is ReconcileOutcome.DUPLICATE
    assert second.entry.id == first.entry.id, "exact duplicate must surface the existing memory"
    assert len(await fetch_memory_rows(memory_user)) == 1


async def test_concurrent_retains_do_not_corrupt_graph_or_journal(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    # Entries must be distinct beyond EPISODE_ENTRY_DEDUPE_RATIO — text differing
    # only by an index ("...entry 0"/"1") matches at ratio 0.96 and would be
    # dropped as a paraphrase, which is unrelated to what this test checks.
    entry_texts = [
        "Booked a table at the trattoria Marco suggested.",
        "Joined the Tuesday five-a-side football game.",
        "Blocked out Friday afternoon for code review.",
    ]
    batches = {
        f"convo {index}": make_batch(
            facts=[
                make_fact(
                    content,
                    category=category,
                    graph=FactGraph(entities=[("Marco", "person")]),
                )
            ],
            entries=[entry_texts[index]],
        )
        for index, (content, category) in enumerate(
            [
                ("Marco recommended a trattoria in Rome.", "travel"),
                ("Marco plays five-a-side football on Tuesdays.", "hobbies"),
                ("Marco's code reviews are scheduled for Friday.", "work"),
            ]
        )
    }

    def respond(messages: list[BaseMessage]) -> ExtractedMemoryBatch:
        transcript = human_prompt(messages)
        for key, batch in batches.items():
            if key in transcript:
                return batch
        raise AssertionError(f"unexpected transcript: {transcript}")

    fake_llm.respond(ExtractedMemoryBatch, respond)
    results = await asyncio.gather(
        *[
            memory_engine.retain(
                memory_user,
                [{"role": "user", "content": key}],
                source_type=MemorySourceType.CONVERSATION,
            )
            for key in batches
        ]
    )
    assert sum(result.new for result in results) == 3

    entities = await fetch_entities(memory_user)
    assert len(entities) == 1, (
        f"concurrent retains created duplicate entities: {[e.name for e in entities]}"
    )

    rows = await fetch_memory_rows(memory_user)
    assert len(rows) == 3
    assert all(row.is_latest for row in rows)
    for row in rows:
        assert await linked_entity_ids(row.id) == {entities[0].id}

    episodes = await fetch_episode_rows(memory_user)
    assert len(episodes) == 1, "concurrent retains must converge on one journal row"
    texts = {entry["text"] for entry in journal_entries(episodes[0])}
    assert texts == set(entry_texts), "concurrent retains lost journal entries"
