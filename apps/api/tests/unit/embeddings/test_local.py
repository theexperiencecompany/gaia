"""app.embeddings.local: the fastembed model loads once, from the baked image dir when present."""

from pathlib import Path
import subprocess
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.constants import memory as memory_constants
from app.constants.memory import (
    LOCAL_EMBEDDING_BATCH_TEXTS,
    LOCAL_EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
    RERANKER_MODEL_NAME,
)
from app.embeddings import local as local_models


@pytest.mark.unit
class TestTheLocalModel:
    @pytest.fixture
    def loader_kwargs(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        """Record what the loader hands fastembed, without loading ONNX."""
        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(local_models, "_local_model", None)

        def record_load(**kwargs: Any) -> MagicMock:
            calls.append(kwargs)
            return MagicMock()

        monkeypatch.setattr(local_models, "TextEmbedding", record_load)
        return calls

    def test_a_baked_model_loads_from_the_image_without_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, loader_kwargs: list[dict[str, Any]]
    ) -> None:
        (tmp_path / LOCAL_EMBEDDING_MODEL.name).mkdir(parents=True)
        monkeypatch.setattr(local_models, "BAKED_MODELS_DIR", str(tmp_path))

        local_models._get_local_model()

        (call,) = loader_kwargs
        assert call["specific_model_path"] == str(tmp_path / LOCAL_EMBEDDING_MODEL.name)

    def test_a_model_missing_from_the_baked_dir_comes_from_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, loader_kwargs: list[dict[str, Any]]
    ) -> None:
        (tmp_path / "some-org" / "other-model").mkdir(parents=True)
        monkeypatch.setattr(local_models, "BAKED_MODELS_DIR", str(tmp_path))

        local_models._get_local_model()

        (call,) = loader_kwargs
        assert call["specific_model_path"] is None
        assert call["cache_dir"] == MODEL_CACHE_DIR

    def test_the_loader_is_given_the_model_cache_and_onnx_limits(
        self, monkeypatch: pytest.MonkeyPatch, loader_kwargs: list[dict[str, Any]]
    ) -> None:
        monkeypatch.setattr(local_models, "BAKED_MODELS_DIR", None)
        monkeypatch.setattr(local_models, "MODEL_CACHE_DIR", "/models/cache")

        local_models._get_local_model()

        assert loader_kwargs == [
            {
                "model_name": LOCAL_EMBEDDING_MODEL.name,
                "cache_dir": "/models/cache",
                "specific_model_path": None,
                "threads": ONNX_INTRA_OP_THREADS,
                "enable_cpu_mem_arena": ONNX_ENABLE_CPU_MEM_ARENA,
            }
        ]

    def test_the_model_loads_once_per_process(self, loader_kwargs: list[dict[str, Any]]) -> None:
        local_models._get_local_model()
        local_models._get_local_model()

        assert len(loader_kwargs) == 1

    def test_passages_go_through_fastembed_in_bounded_batches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Fastembed's default 256 texts per pass materialized multi-GB activations (#918)."""
        model = MagicMock()
        model.embed.return_value = iter([])
        monkeypatch.setattr(local_models, "_local_model", model)

        local_models.embed_local_sync(["a", "b"])

        model.embed.assert_called_once_with(["a", "b"], batch_size=LOCAL_EMBEDDING_BATCH_TEXTS)


@pytest.mark.unit
def test_the_local_models_load_without_any_deployment_configured() -> None:
    """CI's model prefetch and the image bake import this before settings exist (ENV=test there)."""
    probe = "import sys, app.embeddings.local; print('app.config.settings' in sys.modules)"
    finished = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=Path(__file__).resolve().parents[3],
        env={"PATH": "/usr/bin:/bin", "ENV": "test"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.returncode == 0, finished.stderr[-1500:]
    assert finished.stdout.strip() == "False"


class _RecordingReranker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str], int]] = []

    def rerank(self, query: str, documents: list[str], batch_size: int) -> list[float]:
        self.calls.append((query, documents, batch_size))
        return [0.0] * len(documents)


@pytest.mark.unit
@pytest.mark.regression
def test_a_pasted_query_reaches_the_reranker_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: one long pasted message reranked whole held +1.8GB in the API for good."""
    reranker = _RecordingReranker()
    monkeypatch.setattr(local_models, "_reranker", reranker)

    scores = local_models.rerank_local_sync("word " * 3000, ["fact " * 500, "short fact"])

    ((query, documents, batch_size),) = reranker.calls
    assert scores == [0.0, 0.0]
    assert len(query) == memory_constants.RERANK_MAX_CHARS
    assert [len(doc) for doc in documents] == [memory_constants.RERANK_MAX_CHARS, len("short fact")]
    assert batch_size == memory_constants.RERANK_BATCH_TEXTS


@pytest.mark.unit
def test_the_reranker_loads_once_from_the_baked_image_with_the_onnx_limits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[dict[str, Any]] = []
    model = MagicMock()

    def record_load(**kwargs: Any) -> MagicMock:
        calls.append(kwargs)
        return model

    (tmp_path / RERANKER_MODEL_NAME).mkdir(parents=True)
    monkeypatch.setattr(local_models, "_reranker", None)
    monkeypatch.setattr(local_models, "TextCrossEncoder", record_load)
    monkeypatch.setattr(local_models, "BAKED_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(local_models, "MODEL_CACHE_DIR", "/models/cache")

    assert local_models._get_reranker() is model
    assert local_models._get_reranker() is model

    assert calls == [
        {
            "model_name": RERANKER_MODEL_NAME,
            "cache_dir": "/models/cache",
            "specific_model_path": str(tmp_path / RERANKER_MODEL_NAME),
            "threads": ONNX_INTRA_OP_THREADS,
            "enable_cpu_mem_arena": ONNX_ENABLE_CPU_MEM_ARENA,
        }
    ]
