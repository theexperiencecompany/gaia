"""The local models in their own processes: the same answers as the library that ships them, and no stall."""

import asyncio
from collections.abc import Callable
import time

from fastembed.rerank.cross_encoder import TextCrossEncoder
import pytest

from app.constants.memory import MODEL_CACHE_DIR, RERANKER_MODEL_NAME
from app.embeddings import local
from app.embeddings.model_process import ModelProcess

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


@pytest.mark.parametrize(
    ("model", "command", "call"),
    [
        ("_embedder", local._embed_command, lambda: local.embed_local_sync(["warmup"])),
        ("_reranker", local._rerank_command, lambda: local.rerank_local_sync("a", ["b"])),
    ],
    ids=["embedding model", "reranker"],
)
async def test_the_event_loop_runs_while_a_local_model_loads(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    command: Callable[[], list[str]],
    call: Callable[[], object],
) -> None:
    """Regression: onnxruntime held the GIL for the whole load, freezing the server for up to 7 s."""
    monkeypatch.setattr(local, model, ModelProcess("fresh", command))

    assert await _stalled_share(call) < 0.5


def test_the_reranker_scores_as_fastembed_does() -> None:
    query = "what do I do for a living"
    documents = [
        "The user works as a product designer at a bank.",
        "Peanuts.",
        "The user moved to Pune in 2021 and runs 5 km on Sundays. " * 60,
        "用户喜欢喝茶, café au lait and 🍵.",
        "The user's sister is called Anna.",
        "",
    ]
    fastembed = TextCrossEncoder(model_name=RERANKER_MODEL_NAME, cache_dir=MODEL_CACHE_DIR)

    assert local.rerank_local_sync(query, documents) == pytest.approx(
        [float(score) for score in fastembed.rerank(query, [d[:1000] for d in documents])],
        abs=1e-3,
    )
