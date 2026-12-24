"""Unit tests for app.memory.management — correcting and forgetting memories.

Postgres, the vector store, the embedder and the projection scheduler are mocked; the
id-resolution and lineage logic under test is real.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pytest

from app.constants.memory import MemoryDocType, MemoryKind, MemoryShelfLife, MemorySourceType
from app.db import memory_patterns
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model
from app.memory import cap_counter, consolidation, management, pg_store, vector_index
from app.memory.management import MemoryNotFoundError, forget_memory, update_memory
from tests.helpers import last_await

USER = "user-1"


@dataclass(frozen=True)
class RowLineage:
    """Version-chain state for a fabricated MemoryRecord row."""

    is_latest: bool = True
    is_forgotten: bool = False
    version: int = 1
    root_id: uuid.UUID | None = None


def make_row(
    *,
    content: str = "sam works at acme",
    lineage: RowLineage = RowLineage(),
    shelf_life: MemoryShelfLife = MemoryShelfLife.DURABLE,
    forget_after: datetime | None = None,
    category_path: str = "work",
) -> MemoryRecord:
    """Build a durable, current memory row; set the rarer fields on the result you get back."""
    row = MemoryRecord(
        user_id=USER,
        kind=MemoryKind.FACT.value,
        shelf_life=MemoryShelfLife.DURABLE.value,
        content=content,
        category_path=category_path,
        source_type=MemorySourceType.CONVERSATION.value,
        source_conversation_id=None,
        importance=0.5,
        forget_after=None,
    )
    row.id = uuid.uuid4()
    row.version = lineage.version
    row.is_latest = lineage.is_latest
    row.is_forgotten = lineage.is_forgotten
    row.root_id = lineage.root_id
    row.created_at = datetime.now(UTC)
    return row


@dataclass(frozen=True)
class Boundaries:
    """Every mocked I/O edge of update_memory / forget_memory, for assertion."""

    get_memory: AsyncMock
    get_chain: AsyncMock
    supersede_memory: AsyncMock
    mark_forgotten: AsyncMock
    forget_unsupported: AsyncMock
    upsert_memories: AsyncMock
    delete_conversation_chunks: AsyncMock
    embed_batch: AsyncMock
    schedule_consolidation: AsyncMock
    index_memories: AsyncMock


@pytest.fixture
def boundaries() -> Iterator[Boundaries]:
    """Patch every I/O edge of management.update_memory / forget_memory."""
    edges = Boundaries(
        get_memory=AsyncMock(return_value=None),
        get_chain=AsyncMock(return_value=[]),
        supersede_memory=AsyncMock(return_value=None),
        mark_forgotten=AsyncMock(return_value=True),
        forget_unsupported=AsyncMock(return_value=[]),
        upsert_memories=AsyncMock(return_value=None),
        delete_conversation_chunks=AsyncMock(return_value=None),
        embed_batch=AsyncMock(return_value=[[0.1, 0.2]]),
        schedule_consolidation=AsyncMock(return_value=None),
        index_memories=AsyncMock(return_value=None),
    )
    with (
        patch.multiple(
            pg_store,
            get_memory=edges.get_memory,
            get_chain=edges.get_chain,
            supersede_memory=edges.supersede_memory,
            get_entities_for_memories=AsyncMock(return_value={}),
            link_entities=AsyncMock(return_value=None),
            mark_forgotten=edges.mark_forgotten,
        ),
        patch.object(memory_patterns, "forget_unsupported_patterns", edges.forget_unsupported),
        patch.multiple(
            memory_vectors,
            upsert_memories=edges.upsert_memories,
            delete_conversation_chunks=edges.delete_conversation_chunks,
        ),
        patch.object(cap_counter, "adjust_live_count", AsyncMock(return_value=None)),
        patch.multiple(
            management,
            embed_batch=edges.embed_batch,
            invalidate_user_memory_caches=AsyncMock(return_value=None),
            schedule_memory_vfs_sync=MagicMock(return_value=None),
        ),
        patch.object(consolidation, "schedule_consolidation", edges.schedule_consolidation),
        patch.object(vector_index, "index_memories", edges.index_memories),
    ):
        yield edges


@pytest.mark.unit
class TestUpdateMemoryResolvesTheChainHead:
    async def test_a_superseded_id_is_resolved_to_the_live_head(
        self, boundaries: Boundaries
    ) -> None:
        head = make_row(content="sam is a staff engineer at acme", lineage=RowLineage(version=2))
        stale = make_row(
            content="sam works at acme", lineage=RowLineage(is_latest=False, root_id=head.id)
        )
        boundaries.get_memory.return_value = stale
        boundaries.get_chain.return_value = [head, stale]
        boundaries.supersede_memory.return_value = make_row(
            content="corrected", lineage=RowLineage(version=3)
        )

        await update_memory(USER, str(stale.id), "corrected")

        assert last_await(boundaries.supersede_memory).args[0] == str(head.id)

    async def test_a_live_head_is_updated_directly(self, boundaries: Boundaries) -> None:
        head = make_row()
        boundaries.get_memory.return_value = head
        boundaries.supersede_memory.return_value = make_row(
            content="corrected", lineage=RowLineage(version=2)
        )

        await update_memory(USER, str(head.id), "corrected")

        assert last_await(boundaries.supersede_memory).args[0] == str(head.id)
        boundaries.get_chain.assert_not_awaited()

    async def test_the_correction_inherits_the_shelf_life_and_expiry(
        self, boundaries: Boundaries
    ) -> None:
        expiry = datetime(2026, 12, 1, tzinfo=UTC)
        head = make_row()
        head.shelf_life = MemoryShelfLife.STATE.value
        head.forget_after = expiry
        boundaries.get_memory.return_value = head
        boundaries.supersede_memory.return_value = make_row(
            content="corrected", lineage=RowLineage(version=2)
        )

        await update_memory(USER, str(head.id), "corrected")

        record = last_await(boundaries.supersede_memory).args[2]
        assert record.shelf_life == MemoryShelfLife.STATE.value
        assert record.forget_after == expiry

    async def test_the_lookup_is_scoped_to_the_caller(self, boundaries: Boundaries) -> None:
        # A memory id belonging to somebody else must not resolve: the owner is
        # half of the key, not a filter applied afterwards.
        stale = make_row(lineage=RowLineage(is_latest=False))
        head = make_row(lineage=RowLineage(version=2))
        boundaries.get_memory.return_value = stale
        boundaries.get_chain.return_value = [head]
        boundaries.supersede_memory.return_value = make_row(
            content="corrected", lineage=RowLineage(version=3)
        )

        await update_memory(USER, str(stale.id), "corrected")

        assert last_await(boundaries.get_memory).args == (str(stale.id), USER)
        assert last_await(boundaries.get_chain).args == (str(stale.id), USER)


@pytest.mark.unit
class TestUpdateMemoryFailsLoud:
    async def test_an_unknown_id_raises(self, boundaries: Boundaries) -> None:
        boundaries.get_memory.return_value = None

        with pytest.raises(MemoryNotFoundError):
            await update_memory(USER, str(uuid.uuid4()), "corrected")

    async def test_a_malformed_id_raises_instead_of_leaking_a_value_error(
        self, boundaries: Boundaries
    ) -> None:
        boundaries.get_memory.side_effect = ValueError("badly formed hexadecimal UUID string")

        with pytest.raises(MemoryNotFoundError) as raised:
            await update_memory(USER, "not-a-uuid", "corrected")

        assert raised.value.meta == {"memory_id": "not-a-uuid"}

    async def test_a_forgotten_memory_raises(self, boundaries: Boundaries) -> None:
        memory_id = str(uuid.uuid4())
        boundaries.get_memory.return_value = make_row(lineage=RowLineage(is_forgotten=True))

        with pytest.raises(MemoryNotFoundError) as raised:
            await update_memory(USER, memory_id, "corrected")

        assert raised.value.meta == {"memory_id": memory_id}

    async def test_a_chain_with_no_live_head_raises(self, boundaries: Boundaries) -> None:
        stale = make_row(lineage=RowLineage(is_latest=False))
        boundaries.get_memory.return_value = stale
        boundaries.get_chain.return_value = [make_row(lineage=RowLineage(is_latest=False)), stale]

        with pytest.raises(MemoryNotFoundError) as raised:
            await update_memory(USER, str(stale.id), "corrected")

        assert raised.value.meta == {"memory_id": str(stale.id)}

    async def test_a_head_that_vanished_between_resolve_and_write_raises(
        self, boundaries: Boundaries
    ) -> None:
        head = make_row()
        boundaries.get_memory.return_value = head
        boundaries.supersede_memory.return_value = None

        with pytest.raises(MemoryNotFoundError) as raised:
            await update_memory(USER, str(head.id), "corrected")

        assert raised.value.meta == {"memory_id": str(head.id)}


@pytest.mark.unit
class TestUpdateMemoryStoresAPassageEmbedding:
    async def test_the_correction_is_embedded_with_the_document_encoder(
        self, boundaries: Boundaries
    ) -> None:
        # embed_query produces a query-space vector; storing it as the row's
        # document embedding degrades ANN recall against passage vectors.
        head = make_row()
        boundaries.get_memory.return_value = head
        boundaries.supersede_memory.return_value = make_row(
            content="corrected", lineage=RowLineage(version=2)
        )

        await update_memory(USER, str(head.id), "corrected")

        boundaries.embed_batch.assert_awaited_once_with(["corrected"])
        user_id, model, vectors = last_await(boundaries.upsert_memories).args
        assert (user_id, model) == (USER, active_model().name)
        assert [(memory_id, list(vector)) for memory_id, vector in vectors] == [
            (boundaries.supersede_memory.return_value.id, [0.1, 0.2])
        ]

    async def test_the_correction_gets_a_fast_lane_vector_for_its_owner(
        self, boundaries: Boundaries
    ) -> None:
        head = make_row()
        corrected = make_row(content="corrected", lineage=RowLineage(version=2))
        boundaries.get_memory.return_value = head
        boundaries.supersede_memory.return_value = corrected

        await update_memory(USER, str(head.id), "corrected")

        boundaries.index_memories.assert_awaited_once_with(USER, [(corrected.id, "corrected")])


@pytest.mark.unit
class TestUpdateMemoryEmbedsBeforeCommitting:
    async def test_an_embedding_failure_leaves_the_supersession_unwritten(
        self, boundaries: Boundaries
    ) -> None:
        # If the pg supersession commits first, an embedding failure leaves
        # the live row permanently invisible to dense recall.
        head = make_row()
        boundaries.get_memory.return_value = head
        boundaries.embed_batch.side_effect = RuntimeError("embedding sidecar down")

        with pytest.raises(RuntimeError):
            await update_memory(USER, str(head.id), "corrected")

        boundaries.supersede_memory.assert_not_awaited()
        boundaries.upsert_memories.assert_not_awaited()


@pytest.mark.unit
class TestForgetAndUpdateReconsolidateCoreDocuments:
    async def test_updating_a_relationship_fact_reconsolidates_people_and_user_docs(
        self, boundaries: Boundaries
    ) -> None:
        head = make_row(category_path="relationships/sam")
        boundaries.get_memory.return_value = head
        boundaries.supersede_memory.return_value = make_row(
            content="corrected", lineage=RowLineage(version=2), category_path="relationships/sam"
        )

        await update_memory(USER, str(head.id), "corrected")

        boundaries.schedule_consolidation.assert_awaited_once_with(
            USER, {MemoryDocType.PEOPLE_MD, MemoryDocType.USER_MD}
        )

    async def test_forgetting_a_relationship_fact_reconsolidates_people_and_user_docs(
        self, boundaries: Boundaries
    ) -> None:
        row = make_row(category_path="relationships/sam")
        boundaries.get_memory.return_value = row

        assert await forget_memory(USER, str(row.id), "user asked") is True

        boundaries.schedule_consolidation.assert_awaited_once_with(
            USER, {MemoryDocType.PEOPLE_MD, MemoryDocType.USER_MD}
        )

    async def test_forgetting_a_memory_forgets_what_was_concluded_from_it(
        self, boundaries: Boundaries
    ) -> None:
        row = make_row()
        boundaries.get_memory.return_value = row
        await forget_memory(USER, str(row.id), "user asked")
        boundaries.forget_unsupported.assert_awaited_once_with(USER)

    async def test_a_non_durable_fact_schedules_no_reconsolidation(
        self, boundaries: Boundaries
    ) -> None:
        # A state value never feeds a consolidated document, so forgetting it
        # must not trigger a rewrite.
        row = make_row()
        row.shelf_life = MemoryShelfLife.STATE.value
        boundaries.get_memory.return_value = row

        assert await forget_memory(USER, str(row.id), "stale") is True

        boundaries.schedule_consolidation.assert_not_awaited()

    async def test_a_failed_forget_schedules_no_reconsolidation(
        self, boundaries: Boundaries
    ) -> None:
        boundaries.get_memory.return_value = make_row(category_path="relationships/sam")
        boundaries.mark_forgotten.return_value = False

        assert await forget_memory(USER, str(uuid.uuid4()), "user asked") is False

        boundaries.schedule_consolidation.assert_not_awaited()


@pytest.mark.unit
class TestForgetMemoryDeletesConversationChunks:
    async def test_forgetting_a_sourced_fact_deletes_that_conversations_chunks(
        self, boundaries: Boundaries
    ) -> None:
        row = make_row()
        row.source_conversation_id = "conv-42"
        boundaries.get_memory.return_value = row

        assert await forget_memory(USER, str(row.id), "user asked") is True

        boundaries.delete_conversation_chunks.assert_awaited_once_with(USER, "conv-42")

    async def test_forgetting_an_unsourced_fact_touches_no_chunks(
        self, boundaries: Boundaries
    ) -> None:
        row = make_row()
        boundaries.get_memory.return_value = row

        assert await forget_memory(USER, str(row.id), "user asked") is True

        boundaries.delete_conversation_chunks.assert_not_awaited()

    async def test_a_failed_forget_deletes_no_chunks(self, boundaries: Boundaries) -> None:
        sourced = make_row()
        sourced.source_conversation_id = "conv-42"
        boundaries.get_memory.return_value = sourced
        boundaries.mark_forgotten.return_value = False

        assert await forget_memory(USER, str(uuid.uuid4()), "user asked") is False

        boundaries.delete_conversation_chunks.assert_not_awaited()


@pytest.mark.unit
class TestMemoryNotFoundError:
    """The error text is the tool result the model reads — it is a contract.

    The tool used to return "Error: ... not found or already superseded" as an
    ordinary result string; the model read it as success and told the user the
    memory was fixed. Every field below exists to stop that.
    """

    def test_it_names_the_id_and_tells_the_model_not_to_claim_success(self) -> None:
        error = MemoryNotFoundError("mem-42")

        assert error.message == "Memory mem-42 does not exist for this user."
        assert error.why == "The id does not name any memory in this user's store."
        assert error.fix == (
            "Call search_memory to get the current id of the fact you mean, "
            "then retry the correction with that id. Do NOT tell the user "
            "the memory was corrected. It was not."
        )
        assert error.status_code == 404
        assert error.meta == {"memory_id": "mem-42"}
