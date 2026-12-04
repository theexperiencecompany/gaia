"""index_memories: the hosted-model vectors a self-host's fast lane needs beside its local ones."""

from unittest.mock import AsyncMock, patch
import uuid

from app.constants.memory import HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL, MEMORY_VECTOR_MODEL
from app.memory import hosted_embeddings, vector_index, vector_store
from shared.py.wide_events import log

_USER = "507f1f77bcf86cd799439011"
_MEMORIES = [(uuid.uuid4(), "likes tea"), (uuid.uuid4(), "lives in Pune")]


def _run(
    *,
    active: object = LOCAL_EMBEDDING_MODEL,
    configured: bool = True,
    embed: AsyncMock | None = None,
) -> tuple[AsyncMock, AsyncMock]:
    embed = embed or AsyncMock(return_value=[[1.0, 0.0], [0.0, 1.0]])
    upsert = AsyncMock()
    patches = (
        patch.object(vector_index, "active_model", return_value=active),
        patch.object(hosted_embeddings, "configured", return_value=configured),
        patch.object(hosted_embeddings, "embed_documents", new=embed),
        patch.object(vector_store, "upsert_memories", new=upsert),
    )
    for p in patches:
        p.start()
    return embed, upsert


async def _index() -> None:
    await vector_index.index_memories(_USER, _MEMORIES)


async def test_a_local_model_deployment_stores_hosted_vectors_under_the_hosted_model() -> None:
    embed, upsert = _run()
    try:
        await _index()
    finally:
        patch.stopall()

    embed.assert_awaited_once_with(["likes tea", "lives in Pune"])
    upsert.assert_awaited_once_with(
        _USER,
        MEMORY_VECTOR_MODEL,
        [(_MEMORIES[0][0], [1.0, 0.0]), (_MEMORIES[1][0], [0.0, 1.0])],
    )


async def test_nothing_is_written_when_the_active_model_is_the_hosted_one() -> None:
    embed, upsert = _run(active=HOSTED_EMBEDDING_MODEL)
    try:
        await _index()
    finally:
        patch.stopall()

    embed.assert_not_awaited()
    upsert.assert_not_awaited()


async def test_nothing_is_written_without_an_openai_key() -> None:
    embed, upsert = _run(configured=False)
    try:
        await _index()
    finally:
        patch.stopall()

    embed.assert_not_awaited()
    upsert.assert_not_awaited()


async def test_no_memories_means_no_embedding_call() -> None:
    embed, upsert = _run()
    try:
        await vector_index.index_memories(_USER, [])
    finally:
        patch.stopall()

    embed.assert_not_awaited()
    upsert.assert_not_awaited()


async def test_a_failed_hosted_embed_is_logged_and_does_not_fail_the_write() -> None:
    embed, upsert = _run(embed=AsyncMock(side_effect=RuntimeError("openai down")))
    try:
        with patch.object(log, "error") as logged:
            await _index()
    finally:
        patch.stopall()

    upsert.assert_not_awaited()
    assert logged.call_args.kwargs["error_type"] == "RuntimeError"
    assert logged.call_args.kwargs["memory_count"] == 2


async def test_a_failed_upsert_is_logged_and_does_not_fail_the_write() -> None:
    embed, upsert = _run()
    upsert.side_effect = RuntimeError("pg down")
    try:
        with patch.object(log, "error") as logged:
            await _index()
    finally:
        patch.stopall()

    logged.assert_called_once()
