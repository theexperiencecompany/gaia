"""A local model's first use loads it in a thread: the event loop, and every chat on it, keeps running meanwhile."""

import asyncio
from collections.abc import Callable
import time

import pytest

from app.embeddings import local

#: A turn of the loop this late is one nothing else could run in.
_STALL_SECONDS = 0.05


async def _stalled_share(load: Callable[[], object]) -> float:
    """Run load in a thread; return how much of its time the event loop stood still."""
    started = turn = time.monotonic()
    stalled = 0.0
    loading = asyncio.create_task(asyncio.to_thread(load))
    while not loading.done():
        await asyncio.sleep(0)
        late, turn = time.monotonic() - turn, time.monotonic()
        stalled += late if late > _STALL_SECONDS else 0.0
    await loading
    return stalled / (turn - started)


@pytest.mark.regression
@pytest.mark.parametrize(
    ("loaded", "load"),
    [("_local_model", local._get_local_model), ("_reranker", local._get_reranker)],
    ids=["embedding model", "reranker"],
)
async def test_the_event_loop_runs_while_a_local_model_loads(
    monkeypatch: pytest.MonkeyPatch, loaded: str, load: Callable[[], object]
) -> None:
    """Regression: onnxruntime held the GIL for the whole load, freezing the server for up to 7 s."""
    monkeypatch.setattr(local, loaded, None)

    assert await _stalled_share(load) < 0.5
