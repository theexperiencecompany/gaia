"""The local embedding model's process, self-host's: python -m app.embeddings.embed_process [model dir].

Through fastembed, which knows how each model GAIA_EMBEDDING_MODEL may name wants to be read.
Without a model dir it downloads the model into MEMORY_MODEL_CACHE_DIR.
"""

from collections.abc import Callable
import sys
from typing import TypedDict, cast

from fastembed import TextEmbedding

from app.constants.memory import (
    LOCAL_EMBEDDING_BATCH_TEXTS,
    LOCAL_EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
)
from app.embeddings.model_serving import serve


class EmbedPayload(TypedDict):
    """Texts to embed, as search queries or as the passages they are searched in."""

    texts: list[str]
    as_queries: bool


def load_embedder(model_dir: str | None) -> Callable[[object], object]:
    """Return the function that embeds a payload's texts, in order."""
    model = TextEmbedding(
        model_name=LOCAL_EMBEDDING_MODEL.name,
        cache_dir=MODEL_CACHE_DIR,
        specific_model_path=model_dir,
        threads=ONNX_INTRA_OP_THREADS,
        enable_cpu_mem_arena=ONNX_ENABLE_CPU_MEM_ARENA,
    )

    def vectors(payload: object) -> object:
        request: EmbedPayload = cast(EmbedPayload, payload)
        # mxbai is asymmetric: query_embed prefixes the instruction its passages do not have.
        embedded = (
            model.query_embed(request["texts"])
            if request["as_queries"]
            else model.embed(request["texts"], batch_size=LOCAL_EMBEDDING_BATCH_TEXTS)
        )
        return [vector.tolist() for vector in embedded]

    return vectors


if __name__ == "__main__":
    serve(lambda: load_embedder(sys.argv[1] if len(sys.argv) > 1 else None))
