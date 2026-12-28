"""A model in a process of its own, started by its first call and again after it dies.

Its memory, and ONNX Runtime's, stay out of the API, and it can run on a Python the API does not.
"""

from collections.abc import Callable, Sequence
from concurrent.futures import Future
import contextlib
from itertools import count
import json
from pathlib import Path
import subprocess  # nosec B404 -- runs only our own modules
import threading
from typing import IO, cast

from app.constants.log_tags import LogTag
from app.embeddings.model_serving import ModelReply, ModelRequest
from shared.py.wide_events import log

#: Where `python -m app...` finds the app, wherever the API was started from.
_API_ROOT = Path(__file__).resolve().parents[2]


class ModelProcessError(RuntimeError):
    """The model answered with an error, or its process ended before it answered."""


class _Running:
    """One started process and the calls it has not answered."""

    def __init__(self, name: str, command: Sequence[str]) -> None:
        self._name = name
        self._ids = count()
        self._waiting: dict[int, Future[object]] = {}
        self._changing = threading.Lock()
        self._writing = threading.Lock()
        self._ended = threading.Event()
        # nosec justification: the command is our own module and a model directory, never user input.
        self._process = subprocess.Popen(  # nosec B603
            command,
            cwd=_API_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        # Daemon: the API must be able to exit while a model waits for work.
        threading.Thread(target=self._read_replies, daemon=True).start()

    @property
    def ended(self) -> bool:
        """Whether the process is gone, and every call it had failed."""
        return self._ended.is_set()

    def send(self, payload: object) -> Future[object]:
        """Hand the process a call; the future fails if it ends first."""
        future: Future[object] = Future()
        with self._changing:
            if self.ended:
                future.set_exception(self._stopped())
                return future
            call_id = next(self._ids)
            self._waiting[call_id] = future
        stdin = cast("IO[str]", self._process.stdin)
        # The reader sees the same end and fails every waiting call, this one included.
        with self._writing, contextlib.suppress(BrokenPipeError):
            stdin.write(json.dumps(ModelRequest(id=call_id, payload=payload)) + "\n")
            stdin.flush()
        return future

    def _read_replies(self) -> None:
        for line in cast("IO[str]", self._process.stdout):
            self._settle(cast(ModelReply, json.loads(line)))
        code = self._process.wait()
        with self._changing:
            self._ended.set()
            unanswered = list(self._waiting.values())
            self._waiting.clear()
        log.error(
            f"{LogTag.MEMORY} Model process ended",
            model_process=self._name,
            exit_code=code,
            unanswered=len(unanswered),
        )
        for future in unanswered:
            future.set_exception(self._stopped())

    def _settle(self, reply: ModelReply) -> None:
        if "loaded_s" in reply:
            log.info(
                f"{LogTag.MEMORY} Model process ready",
                model_process=self._name,
                duration_s=round(reply["loaded_s"], 2),
            )
            return
        with self._changing:
            future = self._waiting.pop(reply["id"])
        if "error" in reply:
            future.set_exception(ModelProcessError(reply["error"]))
        else:
            future.set_result(reply["result"])

    def _stopped(self) -> ModelProcessError:
        return ModelProcessError(f"the {self._name} process ended before it answered")


class ModelProcess:
    """Calls into one model, from any thread."""

    def __init__(self, name: str, command: Callable[[], Sequence[str]]) -> None:
        self._name = name
        self._command = command
        self._running: _Running | None = None
        self._starting = threading.Lock()

    def call(self, payload: object) -> object:
        """Return the model's answer, starting its process first if none is running."""
        with self._starting:
            if self._running is None or self._running.ended:
                self._running = _Running(self._name, self._command())
            running = self._running
        return running.send(payload).result()
