"""The model process's side of the pipe: one JSON request a line in, one reply a line out, as each finishes.

Keep the imports light: whatever this imports, every model process holds.
"""

from collections.abc import Callable
import ctypes
import json
import platform
import sys
import threading
import time
from typing import TypedDict

from app.constants.memory import MODEL_PROCESS_THREADS
from app.utils.concurrency import ContextThreadPoolExecutor


class ModelRequest(TypedDict):
    """One call to the model; the reply carries the same id."""

    id: int
    payload: object


class ModelReply(TypedDict, total=False):
    """A call's result or error, or, first of all, how long the model took to load."""

    id: int
    result: object
    error: str
    loaded_s: float


def return_freed_memory() -> None:
    """Hand back what a load allocated and freed: glibc keeps it otherwise, ~350 MB after the embedding model."""
    if platform.libc_ver()[0] == "glibc":
        # pragma: no mutate start — 0 or 1 byte left at the top, and None or "" for this process, are the same call
        ctypes.CDLL(None).malloc_trim(0)
        # pragma: no mutate end


def serve(load: Callable[[], Callable[[object], object]]) -> None:
    """Load the model, then answer requests until the API closes the pipe, which it does by exiting."""
    writing = threading.Lock()

    def reply(message: ModelReply) -> None:
        with writing:
            sys.stdout.write(json.dumps(message) + "\n")
            sys.stdout.flush()

    started = time.perf_counter()
    answer = load()
    return_freed_memory()
    reply({"loaded_s": time.perf_counter() - started})

    def handle(request: ModelRequest) -> None:
        try:
            reply({"id": request["id"], "result": answer(request["payload"])})
        except (
            Exception
        ) as exc:  # the API raises it for the one caller; the others keep their model
            reply({"id": request["id"], "error": f"{type(exc).__name__}: {exc}"})

    with ContextThreadPoolExecutor(MODEL_PROCESS_THREADS) as pool:
        for line in sys.stdin:
            pool.submit(handle, json.loads(line))
