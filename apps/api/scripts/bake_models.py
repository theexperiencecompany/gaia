"""Download the memory engine's ONNX models at pinned commits into an image directory, weights beside the graph.

Run by apps/api/Dockerfile's models stage as: bake_models.py <target dir> <repo>@<sha> ...
Each repo lands in <target dir>/<repo>, the layout app/embeddings/engine.py loads
through MEMORY_BAKED_MODELS_DIR.
"""

import argparse
from pathlib import Path
import shutil

from huggingface_hub import snapshot_download
from onnxruntime import (
    GraphOptimizationLevel,  # ty: ignore[possibly-missing-import]  # defined under a try that re-raises
    InferenceSession,
    SessionOptions,  # ty: ignore[possibly-missing-import]  # defined under a try that re-raises
)

# Exactly what fastembed reads for these models: tokenizer/config files plus model_file.
FASTEMBED_FILES = [
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "onnx/model.onnx",
]

# Smaller initializers (axes, shapes) stay in the graph file, where reading them costs nothing.
SPLIT_FROM_BYTES = 1024


def split_weights(model: Path) -> None:
    """Move the model's weights to a file beside it, which loading maps instead of copying into memory.

    Basic optimisation only: a higher level writes a graph fit for the building machine's CPU.
    """
    split = model.with_suffix(".split")
    options = SessionOptions()
    options.graph_optimization_level = GraphOptimizationLevel.ORT_ENABLE_BASIC
    options.optimized_model_filepath = str(split)
    for key, value in {
        "file_name": f"{model.name}_data",
        "min_size_in_bytes": str(SPLIT_FROM_BYTES),
    }.items():
        options.add_session_config_entry(
            f"session.optimized_model_external_initializers_{key}", value
        )
    InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    split.replace(model)


def bake(target_root: Path, specs: list[str]) -> None:
    """Bake each <repo>@<sha> spec into target_root/<repo>, dropping the hub's local metadata."""
    for spec in specs:
        repo, revision = spec.split("@")
        target = target_root / repo
        snapshot_download(repo, revision=revision, local_dir=target, allow_patterns=FASTEMBED_FILES)
        shutil.rmtree(target / ".cache")
        split_weights(target / "onnx/model.onnx")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target_root", type=Path)
    parser.add_argument("specs", nargs="+", metavar="repo@sha")
    args = parser.parse_args()
    bake(args.target_root, args.specs)
