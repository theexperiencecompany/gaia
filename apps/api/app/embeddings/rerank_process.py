"""The memory reranker's process: python -m app.embeddings.rerank_process <model dir>.

On ONNX Runtime alone: importing fastembed holds more than this model does.
"""

from collections.abc import Callable
import json
from pathlib import Path
import sys
from typing import TypedDict, cast

import numpy as np
from onnxruntime import (
    InferenceSession,
    SessionOptions,  # ty: ignore[possibly-missing-import]  # defined under a try that re-raises
)
from tokenizers import Tokenizer

from app.constants.memory import (
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
    RERANK_BATCH_TEXTS,
)
from app.embeddings.model_serving import serve


class RerankPayload(TypedDict):
    """What to score, and against what."""

    query: str
    documents: list[str]


class _TokenizerConfig(TypedDict):
    """The part of tokenizer_config.json that says how to cut and pad."""

    model_max_length: int
    pad_token: str


def _tokenizer(model_dir: Path) -> Tokenizer:
    config: _TokenizerConfig = cast(
        _TokenizerConfig,
        json.loads((model_dir / "tokenizer_config.json").read_text(encoding="utf-8")),
    )
    tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=config["model_max_length"])
    tokenizer.enable_padding(
        pad_id=tokenizer.token_to_id(config["pad_token"]), pad_token=config["pad_token"]
    )
    return tokenizer


def _session(model_dir: Path) -> InferenceSession:
    options = SessionOptions()
    options.intra_op_num_threads = ONNX_INTRA_OP_THREADS
    options.enable_cpu_mem_arena = ONNX_ENABLE_CPU_MEM_ARENA
    # A layout is cached per input shape, and nearly every batch has a new one.
    options.enable_mem_pattern = False
    # Prepacking copies the mapped weights: 97 MB held instead of 42, for a fifth more speed.
    options.add_session_config_entry("session.disable_prepacking", "1")
    return InferenceSession(
        str(model_dir / "onnx" / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )


def load_reranker(model_dir: Path) -> Callable[[object], object]:
    """Return the function that scores a payload's documents against its query, in their order."""
    tokenizer, session = _tokenizer(model_dir), _session(model_dir)
    wanted = {tensor.name for tensor in session.get_inputs()}

    def scores(payload: object) -> object:
        request: RerankPayload = cast(RerankPayload, payload)
        documents = request["documents"]
        found = np.empty(len(documents))
        # A batch is padded to its longest, so similar lengths go together.
        by_length = sorted(range(len(documents)), key=lambda index: len(documents[index]))
        for start in range(0, len(by_length), RERANK_BATCH_TEXTS):
            batch = by_length[start : start + RERANK_BATCH_TEXTS]
            encoded = tokenizer.encode_batch([(request["query"], documents[i]) for i in batch])
            tensors = {
                "input_ids": [text.ids for text in encoded],
                "attention_mask": [text.attention_mask for text in encoded],
                "token_type_ids": [text.type_ids for text in encoded],
            }
            feed = {name: np.array(rows) for name, rows in tensors.items() if name in wanted}
            found[batch] = np.asarray(session.run(None, feed)[0])[:, 0]
        return found.tolist()

    return scores


if __name__ == "__main__":
    serve(lambda: load_reranker(Path(sys.argv[1])))
