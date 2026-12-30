"""Stand-ins for the local models' libraries, which are installed only in the models' own environment.

The tests here import app.embeddings.rerank_process and embed_process to check their batching, with
the model replaced; what runs the real libraries goes through MODEL_PYTHON.
"""

import importlib.util
import sys
from types import ModuleType
from unittest.mock import MagicMock


def _stand_in(name: str) -> ModuleType:
    module = ModuleType(name)
    module.__dict__["__getattr__"] = lambda attribute: MagicMock(name=f"{name}.{attribute}")
    return module


def stand_in_for_missing_libraries() -> None:
    for name in ("fastembed", "onnxruntime"):
        if name not in sys.modules and importlib.util.find_spec(name) is None:
            sys.modules[name] = _stand_in(name)
