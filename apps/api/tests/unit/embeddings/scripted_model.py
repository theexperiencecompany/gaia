"""A model that does what it is asked: run as a script by test_model_process."""

import os
from pathlib import Path
import threading

from app.embeddings.model_serving import serve

_released = threading.Event()


def _answer(payload: object) -> object:
    match payload:
        case "die":
            os._exit(3)
        case "refuse":
            raise ValueError("too long")
        case "wait":
            return "waited" if _released.wait(20) else "gave up"
        case "release":
            _released.set()
            return "released"
        case "pid":
            return os.getpid()
        case "folder":
            return str(Path.cwd())
        case _:
            return payload


if __name__ == "__main__":
    serve(lambda: _answer)
