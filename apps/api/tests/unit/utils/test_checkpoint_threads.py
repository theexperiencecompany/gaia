"""Which checkpoint threads a conversation owns, and which ids may name a conversation."""

import pytest

from app.utils.checkpoint_threads import (
    executor_thread_id,
    is_conversation_id,
    spawn_thread_id,
    threads_owned_by,
    workflow_thread_id,
)

CHAT = "0b9cbb0e-6d0c-4c1f-9d63-6a2f2f1c7a55"
OTHER = "7c1f0a52-3a1e-4f0b-8f0e-2b1d9f0c4e11"


def _owns(conversation_ids: list[str], thread_id: str) -> bool:
    owned = threads_owned_by(conversation_ids)
    return thread_id in owned.thread_ids or thread_id.startswith(tuple(owned.spawn_prefixes))


def _lanes(conversation_id: str) -> list[str]:
    lanes = [
        conversation_id,
        executor_thread_id(conversation_id),
        spawn_thread_id(conversation_id, "call_1"),
    ]
    return [*lanes, *(workflow_thread_id(lane) for lane in lanes)]


def test_the_stored_names_of_a_chats_lanes() -> None:
    assert _lanes(CHAT) == [
        CHAT,
        f"executor_{CHAT}",
        f"spawn_{CHAT}_call_1",
        f"workflow_{CHAT}",
        f"workflow_executor_{CHAT}",
        f"workflow_spawn_{CHAT}_call_1",
    ]


def test_every_chat_asked_for_owns_all_its_lanes() -> None:
    assert all(_owns([CHAT, OTHER], thread) for thread in [*_lanes(CHAT), *_lanes(OTHER)])


@pytest.mark.parametrize("asked", [OTHER, CHAT[:8], CHAT[-12:], "e", "-", "_", "%", "", "spawn"])
def test_an_id_that_is_not_the_chats_own_reaches_none_of_its_lanes(asked: str) -> None:
    assert not any(_owns([asked], thread) for thread in _lanes(CHAT))


def test_no_chats_own_no_threads() -> None:
    assert threads_owned_by([]) == ([], [])


def test_a_uuid_names_a_conversation() -> None:
    assert is_conversation_id(CHAT)


@pytest.mark.parametrize(
    "value",
    ["", "e", CHAT.upper(), CHAT.replace("-", ""), f"{{{CHAT}}}", f"urn:uuid:{CHAT}", f" {CHAT}"]
    + _lanes(CHAT)[1:],
)
def test_anything_else_names_no_conversation(value: str) -> None:
    assert not is_conversation_id(value)
