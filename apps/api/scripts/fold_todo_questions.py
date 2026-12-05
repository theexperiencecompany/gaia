"""Fold each tracked todo's waiting_on='user' question into an ask_user question, and drop the old fields.

A todo that waited on the user kept its question on the todo (question, if_no_reply,
default_action, re-ask and hold counters). ask_user is now the one way to ask: the question
is a wait in its chat, which holds the todo's runs until it is answered or expires. Each open
todo still waiting keeps its question as such a wait, starting its life now; every todo that
waited on the user waits on time instead, its next check unchanged; the old fields go.
Re-running finds nothing left to fold. The previous release keeps serving while this runs and
may write the old shape meanwhile (TodoDocument reads its 'user' as time); the next release's
contract_moved_fields runs this again to fold that too.

    cd apps/api && uv run python -m scripts.fold_todo_questions [--apply]
"""

import asyncio
from datetime import UTC, datetime

from app.constants.todos import LEGACY_WAITING_ON_USER, WaitingOn
from app.constants.waits import WaitCondition, WaiterKind
from app.db.mongodb.collections import get_async_collection
from scripts._cli import apply_requested

#: The todo fields the old question lived in.
_QUESTION_FIELDS = ("question", "if_no_reply", "default_action", "reasks_used", "hold_checks")

todos_collection = get_async_collection("todos")
conversations_collection = get_async_collection("conversations")
waits_collection = get_async_collection("waits")


async def migrate(apply: bool) -> int:
    """Fold every todo's question into a wait and drop the old fields; return how many todos it touched."""
    mode = "APPLY" if apply else "DRY RUN"
    print(f"[{mode}] Folding todo questions into ask_user questions...\n")
    asking = {"waiting_on": LEGACY_WAITING_ON_USER}
    carrying = {"$or": [asking, *({field: {"$exists": True}} for field in _QUESTION_FIELDS)]}
    touched = await todos_collection.count_documents(carrying)
    kept = 0
    async for todo in todos_collection.find(
        {**asking, "completed": {"$ne": True}, "question": {"$nin": [None, ""]}},
        {"_id": 1, "user_id": 1, "question": 1},
    ):
        chat = await conversations_collection.find_one(
            {"user_id": todo["user_id"], "todo_id": str(todo["_id"])}, {"conversation_id": 1}
        )
        if chat is None:
            print(f"  todo {todo['_id']}: no chat to ask in, its question is dropped")
            continue
        kept += 1
        if apply:
            await _keep_question(
                todo["user_id"], str(todo["_id"]), chat["conversation_id"], todo["question"]
            )
    if apply:
        await todos_collection.update_many(asking, {"$set": {"waiting_on": WaitingOn.TIME.value}})
        await todos_collection.update_many(
            carrying, {"$unset": dict.fromkeys(_QUESTION_FIELDS, "")}
        )
    print(f"[{mode}] Done. todos={touched} questions_kept={kept}")
    if not apply:
        print("Re-run with --apply to write these changes.")
    return touched


async def _keep_question(user_id: str, todo_id: str, conversation_id: str, question: str) -> None:
    """Keep the todo waiting on its question in its chat, as ask_user keeps one (WaitsRepository.keep)."""
    await waits_collection.update_one(
        {
            "user_id": user_id,
            "condition": WaitCondition.QUESTION_ANSWERED.value,
            "subject_id": conversation_id,
            "waiter": WaiterKind.TODO.value,
            "waiter_id": todo_id,
        },
        {"$set": {"subject_name": question, "stream_id": None, "created_at": datetime.now(UTC)}},
        upsert=True,
    )


if __name__ == "__main__":
    asyncio.run(migrate(apply=apply_requested(__doc__)))
