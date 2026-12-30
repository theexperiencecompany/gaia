"""app.embeddings.local: which process each local call goes to, and what it is asked."""

from pathlib import Path
import subprocess
import sys

import pytest

from app.constants.memory import (
    LOCAL_EMBEDDING_MODEL,
    MODEL_PROCESS_IDLE_TIMEOUT_S,
    MODEL_PYTHON,
    RERANK_MAX_CHARS,
    RERANKER_MODEL_NAME,
    RERANKER_MODEL_REVISION,
)
from app.embeddings import local


class _AskedModel:
    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.asked: list[object] = []

    def call(self, payload: object) -> object:
        self.asked.append(payload)
        return self.answer


@pytest.mark.unit
class TestWhereAModelIsLoadedFrom:
    def test_a_baked_model_is_loaded_from_the_image(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(local, "BAKED_MODELS_DIR", str(tmp_path))
        for name in (LOCAL_EMBEDDING_MODEL.name, RERANKER_MODEL_NAME):
            (tmp_path / name).mkdir(parents=True)

        assert local._embed_command() == [
            MODEL_PYTHON,
            "-m",
            "app.embeddings.embed_process",
            str(tmp_path / LOCAL_EMBEDDING_MODEL.name),
        ]
        assert local._rerank_command() == [
            MODEL_PYTHON,
            "-m",
            "app.embeddings.rerank_process",
            str(tmp_path / RERANKER_MODEL_NAME),
        ]

    @pytest.mark.parametrize("baked", [True, False], ids=["another model baked", "none baked"])
    def test_a_model_the_image_lacks_comes_through_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, baked: bool
    ) -> None:
        downloads: list[tuple[str, dict[str, object]]] = []

        def download(name: str, **kwargs: object) -> str:
            downloads.append((name, kwargs))
            return "/cache/jina"

        monkeypatch.setattr(local, "BAKED_MODELS_DIR", str(tmp_path) if baked else None)
        monkeypatch.setattr(local, "MODEL_CACHE_DIR", "/cache")
        monkeypatch.setattr(local, "snapshot_download", download)

        assert local._embed_command() == [MODEL_PYTHON, "-m", "app.embeddings.embed_process"]
        assert local._rerank_command()[-1] == "/cache/jina"
        assert downloads == [
            (
                RERANKER_MODEL_NAME,
                {
                    "revision": RERANKER_MODEL_REVISION,
                    "cache_dir": "/cache",
                    "allow_patterns": ["*.json", "onnx/model.onnx"],
                },
            )
        ]


@pytest.mark.unit
class TestWhatAModelIsAsked:
    def test_passages_and_queries_are_embedded_differently(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        model = _AskedModel([[0.5, 1.0]])
        monkeypatch.setattr(local, "_embedder", model)

        assert local.embed_local_sync(["a passage"]) == [[0.5, 1.0]]
        assert local.embed_local_query_sync("a query") == [0.5, 1.0]
        assert model.asked == [
            {"texts": ["a passage"], "as_queries": False},
            {"texts": ["a query"], "as_queries": True},
        ]

    def test_a_pasted_query_reaches_the_reranker_bounded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: one long pasted message reranked whole held +1.8GB for good."""
        model = _AskedModel([0.25, -1.0])
        monkeypatch.setattr(local, "_reranker", model)
        query, fact = "word " * 3000, "fact " * 500

        assert local.rerank_local_sync(query, [fact, "short fact"]) == [0.25, -1.0]
        assert model.asked == [
            {
                "query": query[:RERANK_MAX_CHARS],
                "documents": [fact[:RERANK_MAX_CHARS], "short fact"],
            }
        ]


@pytest.mark.unit
def test_local_model_processes_configure_idle_timeout() -> None:
    assert local._embedder._idle_timeout_s == MODEL_PROCESS_IDLE_TIMEOUT_S
    assert local._reranker._idle_timeout_s == MODEL_PROCESS_IDLE_TIMEOUT_S


@pytest.mark.unit
def test_the_api_holds_no_model_library_and_needs_no_deployment() -> None:
    """CI's model prefetch imports this before settings exist; the API must not carry the models' libraries."""
    probe = (
        "import sys, app.embeddings.local; "
        "print([m for m in ('app.config.settings', 'fastembed', 'onnxruntime') if m in sys.modules])"
    )
    finished = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=Path(__file__).resolve().parents[3],
        env={"PATH": "/usr/bin:/bin", "ENV": "test"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.returncode == 0, finished.stderr[-1500:]
    assert finished.stdout.strip() == "[]"
