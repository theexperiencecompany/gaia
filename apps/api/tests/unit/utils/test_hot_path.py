"""The reply gate: optional writes spawned in an attempt wait for its reply to open, or its end."""

import asyncio

from app.utils.hot_path import after_reply_shown, reply_shown, reply_shown_gate


async def test_a_writer_inside_an_attempt_waits_for_its_reply_to_open() -> None:
    with reply_shown_gate():
        writer = asyncio.create_task(after_reply_shown())
        await asyncio.sleep(0)
        assert not writer.done()

        reply_shown()
        async with asyncio.timeout(1):
            await writer


async def test_an_attempt_that_ends_without_a_reply_releases_its_writers() -> None:
    with reply_shown_gate():
        writer = asyncio.create_task(after_reply_shown())
        await asyncio.sleep(0)
        assert not writer.done()
    async with asyncio.timeout(1):
        await writer


async def test_outside_any_attempt_a_writer_runs_at_once_and_shown_is_a_no_op() -> None:
    reply_shown()
    async with asyncio.timeout(1):
        await after_reply_shown()
