"""Nightly: learn what each user who said something new that day keeps doing."""

import asyncio
from datetime import UTC, datetime, timedelta

from app.constants.log_tags import LogTag
from app.constants.memory import PATTERN_USER_CONCURRENCY, PATTERN_USERS_PER_RUN
from app.db import memory_patterns
from app.db.repositories.users import user_repository
from app.memory.patterns import learn_patterns
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def learn_memory_patterns(_ctx: ArqJobContext) -> str:
    """Look for patterns for every user with new memories; one user's failure costs only theirs."""
    since = datetime.now(UTC) - timedelta(days=1)
    user_ids = await memory_patterns.users_with_new_memories(since, limit=PATTERN_USERS_PER_RUN)
    slots = asyncio.Semaphore(PATTERN_USER_CONCURRENCY)

    async def learn(user_id: str) -> int:
        async with slots:
            user = await user_repository.get(user_id)
            if user is not None and user.deletion is not None:
                return 0
            return await learn_patterns(user_id, (user.name if user else None) or "the user")

    results = await asyncio.gather(
        *(learn(user_id) for user_id in user_ids), return_exceptions=True
    )
    failed = 0
    for user_id, result in zip(user_ids, results, strict=True):  # pragma: no mutate
        if isinstance(result, BaseException):
            failed += 1
            log.error(
                f"{LogTag.WORKER} memory patterns failed",
                user_id=user_id,
                error=str(result),
                error_type=type(result).__name__,
            )
    kept = sum(result for result in results if isinstance(result, int))
    log.set(memory_patterns={"users": len(user_ids), "patterns": kept, "failed": failed})
    return f"users={len(user_ids)} patterns={kept} failed={failed}"
