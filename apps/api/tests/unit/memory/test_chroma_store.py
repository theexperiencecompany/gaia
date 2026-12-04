"""Unit tests for app.memory.chroma_store — per-conversation chunk deletion.

The Chroma server is faked at the client seam; collection naming, per-model
routing and the id-prefix selection under test are real.
"""

import asyncio
from collections.abc import Iterator
import threading
from unittest.mock import AsyncMock, patch

from chromadb.errors import NotFoundError, UniqueConstraintError
import pytest

from app.constants.memory import (
    CHROMA_CONVERSATION_CHUNKS_COLLECTION,
    CHROMA_MEMORIES_COLLECTION,
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_MODEL,
)
from app.db.chroma.chromadb import ChromaClient
from app.memory import chroma_store
from app.memory.chroma_store import MEMORY_COLLECTIONS, collection_name

USER = "user-1"


def _collection(ids: list[str]) -> AsyncMock:
    collection = AsyncMock()
    collection.get.return_value = {"ids": ids}
    return collection


@pytest.mark.unit
class TestDeleteConversationChunks:
    async def test_only_the_forgotten_conversations_chunks_are_deleted(self) -> None:
        collection = _collection([f"{USER}:conv-1:0", f"{USER}:conv-1:1", f"{USER}:conv-2:0"])
        with patch.object(chroma_store, "_every_existing", AsyncMock(return_value=[collection])):
            await chroma_store.delete_conversation_chunks(USER, "conv-1")

        collection.get.assert_awaited_once_with(where={"user_id": USER}, include=[])
        collection.delete.assert_awaited_once_with(ids=[f"{USER}:conv-1:0", f"{USER}:conv-1:1"])

    async def test_a_source_id_prefix_collision_is_not_deleted(self) -> None:
        # "conv-1" must not match "conv-12" — the trailing colon is part of
        # the id shape and the selection boundary.
        collection = _collection([f"{USER}:conv-12:0", f"{USER}:conv-1:0"])
        with patch.object(chroma_store, "_every_existing", AsyncMock(return_value=[collection])):
            await chroma_store.delete_conversation_chunks(USER, "conv-1")

        collection.delete.assert_awaited_once_with(ids=[f"{USER}:conv-1:0"])

    async def test_no_matching_chunks_issues_no_delete(self) -> None:
        collection = _collection([f"{USER}:conv-2:0"])
        with patch.object(chroma_store, "_every_existing", AsyncMock(return_value=[collection])):
            await chroma_store.delete_conversation_chunks(USER, "conv-1")

        collection.delete.assert_not_awaited()


class _TwoModelChromaServer:
    """Holds collections by name; a name never created is missing, as on a real server."""

    def __init__(self, names: list[str]) -> None:
        self.collections = {name: _collection([]) for name in names}

    async def get_collection(self, name: str, **_: object) -> AsyncMock:
        if name not in self.collections:
            raise NotFoundError(f"Collection [{name}] does not exist")
        return self.collections[name]

    async def get_or_create_collection(self, name: str, **_: object) -> AsyncMock:
        self.collections.setdefault(name, _collection([]))
        return self.collections[name]


def _names(base: str) -> tuple[str, str]:
    return (
        collection_name(base, HOSTED_EMBEDDING_MODEL),
        collection_name(base, LOCAL_EMBEDDING_MODEL),
    )


@pytest.mark.unit
class TestOneCollectionSetPerModel:
    @pytest.fixture
    def server(self) -> Iterator[_TwoModelChromaServer]:
        names = [name for base in MEMORY_COLLECTIONS for name in _names(base)]
        server = _TwoModelChromaServer(names)
        chroma_store._loop_states.clear()
        with (
            patch.object(ChromaClient, "get_client", AsyncMock(return_value=server)),
            patch.object(chroma_store, "active_model", return_value=HOSTED_EMBEDDING_MODEL),
        ):
            yield server
        chroma_store._loop_states.clear()

    async def test_writes_go_to_the_active_model_s_collection_only(
        self, server: _TwoModelChromaServer
    ) -> None:
        await chroma_store.upsert_conversation_chunks(
            [
                {
                    "id": f"{USER}:conv-1:0",
                    "embedding": [0.1],
                    "document": "hi",
                    "metadata": {"user_id": USER, "date": "2026-12-04"},
                }
            ]
        )

        hosted, local = _names(CHROMA_CONVERSATION_CHUNKS_COLLECTION)
        server.collections[hosted].upsert.assert_awaited_once()
        server.collections[local].upsert.assert_not_awaited()

    async def test_deleting_a_user_reaches_every_model_s_collections(
        self, server: _TwoModelChromaServer
    ) -> None:
        await chroma_store.delete_user(USER)

        for collection in server.collections.values():
            collection.delete.assert_awaited_once_with(where={"user_id": USER})

    async def test_a_model_with_no_collection_is_skipped(
        self, server: _TwoModelChromaServer
    ) -> None:
        hosted, local = _names(CHROMA_MEMORIES_COLLECTION)
        del server.collections[local]

        await chroma_store.delete_ids(["m1"])

        server.collections[hosted].delete.assert_awaited_once_with(ids=["m1"])

    def test_the_two_models_name_different_collections(self) -> None:
        hosted, local = _names(CHROMA_MEMORIES_COLLECTION)
        assert hosted != local


class _RacyChromaServer:
    """A shared Chroma server where a concurrent creator won the race.

    list_collections returns a stale (empty) snapshot while the collection
    is in fact already registered, so the old check-then-create path calls
    create_collection and the server rejects it as a duplicate — exactly
    the Collection [...] already exists teardown failure seen under xdist.
    get_or_create_collection reads the real state and returns it.
    """

    def __init__(self, existing: dict[str, AsyncMock]) -> None:
        self._collections = existing

    async def list_collections(self) -> list[AsyncMock]:
        return []

    async def create_collection(self, name: str, **_: object) -> AsyncMock:
        if name in self._collections:
            raise UniqueConstraintError(f"Collection [{name}] already exists")
        self._collections[name] = AsyncMock()
        return self._collections[name]

    async def get_collection(self, name: str, **_: object) -> AsyncMock:
        return self._collections[name]

    async def get_or_create_collection(self, name: str, **_: object) -> AsyncMock:
        if name not in self._collections:
            self._collections[name] = AsyncMock()
        return self._collections[name]


@pytest.mark.unit
@pytest.mark.regression
class TestGetCollectionConcurrentCreate:
    async def test_get_collection_survives_a_concurrent_creator(self) -> None:
        name = CHROMA_CONVERSATION_CHUNKS_COLLECTION
        existing = AsyncMock()
        server = _RacyChromaServer({name: existing})
        # Drop the per-loop cache so _get_collection actually queries the client.
        chroma_store._loop_states.clear()

        with patch.object(ChromaClient, "get_client", AsyncMock(return_value=server)):
            collection = await chroma_store._get_collection(name)

        assert collection is existing


class _ConflictingChromaServer:
    """A server whose get-or-create rejects a differing persisted embedding function, exercising the plain-get fallback."""

    def __init__(self, by_name: dict[str, AsyncMock]) -> None:
        self._by_name = by_name

    async def get_or_create_collection(self, name: str, **_: object) -> AsyncMock:
        raise ValueError(
            f"An embedding function already exists in the collection configuration: {name}"
        )

    async def get_collection(self, name: str, **_: object) -> AsyncMock:
        return self._by_name[name]


@pytest.mark.unit
class TestGetCollectionEmbeddingConflictFallback:
    async def test_falls_back_to_plain_get_for_the_same_collection(self) -> None:
        name = CHROMA_CONVERSATION_CHUNKS_COLLECTION
        existing = AsyncMock()
        server = _ConflictingChromaServer({name: existing})
        chroma_store._loop_states.clear()

        with patch.object(ChromaClient, "get_client", AsyncMock(return_value=server)):
            collection = await chroma_store._get_collection(name)

        assert collection is existing


@pytest.mark.unit
class TestLoopStateEviction:
    async def test_a_closed_loops_state_is_dropped_on_next_access(self) -> None:
        seen: list[int] = []

        def _use_and_close() -> None:
            async def _main() -> None:
                seen.append(id(asyncio.get_running_loop()))
                chroma_store._loop_state()

            asyncio.run(_main())

        thread = threading.Thread(target=_use_and_close)
        thread.start()
        thread.join()
        (loop_id,) = seen
        assert loop_id in chroma_store._loop_states
        collections, lock = chroma_store._loop_state()
        assert chroma_store._loop_state()[0] is collections
        assert chroma_store._loop_state()[1] is lock
        assert loop_id not in chroma_store._loop_states
