# The part of fastembed we call: it is installed only in the local models' own environment.

from collections.abc import Iterable, Sequence

import numpy as np
from numpy.typing import NDArray

class TextEmbedding:
    def __init__(
        self,
        model_name: str = ...,
        cache_dir: str | None = None,
        threads: int | None = None,
        *,
        specific_model_path: str | None = None,
        enable_cpu_mem_arena: bool = ...,
    ) -> None: ...
    def embed(
        self, documents: str | Iterable[str], batch_size: int = 256
    ) -> Iterable[NDArray[np.float32]]: ...
    def query_embed(self, query: str | Sequence[str]) -> Iterable[NDArray[np.float32]]: ...
