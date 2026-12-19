"""The memory store's core documents on real Postgres: one row per user and type, versioned on every rewrite."""

from __future__ import annotations

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import MemoryDocType
from app.memory.pg_store.documents import get_document, get_documents, upsert_document

USER = "507f1f77bcf86cd799439011"
OTHER = "507f1f77bcf86cd799439012"


async def test_a_rewrite_replaces_the_content_and_bumps_the_version(make_user: MakeUser) -> None:
    await make_user(USER)

    first = await upsert_document(USER, MemoryDocType.USER_MD, "v1")
    second = await upsert_document(USER, MemoryDocType.USER_MD, "v2")

    assert (first.id, first.version, first.content) == (second.id, 1, "v1")
    assert (second.version, second.content) == (2, "v2")
    stored = await get_document(USER, MemoryDocType.USER_MD)
    assert stored is not None and (stored.version, stored.content) == (2, "v2")


async def test_a_read_returns_only_the_users_own_documents_by_type(make_user: MakeUser) -> None:
    await make_user(USER)
    await make_user(OTHER)
    await upsert_document(USER, MemoryDocType.USER_MD, "user")
    await upsert_document(USER, MemoryDocType.AGENDA_MD, "agenda")
    await upsert_document(OTHER, MemoryDocType.MEMORY_MD, "other")

    documents = await get_documents(USER)

    assert [(d.doc_type, d.content) for d in documents] == [
        (MemoryDocType.AGENDA_MD.value, "agenda"),
        (MemoryDocType.USER_MD.value, "user"),
    ]
    assert await get_document(USER, MemoryDocType.MEMORY_MD) is None


@pytest.mark.usefixtures("pg_engine")
async def test_a_user_with_no_documents_reads_none() -> None:
    assert await get_documents(USER) == []
