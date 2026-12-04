"""app.embeddings.engine: GAIA Cloud embeds with OpenAI, self-host with the local model."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from app.config.settings import settings
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_BATCH_TEXTS,
    LOCAL_EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
    RERANKER_MODEL_NAME,
)
from app.embeddings import engine as embeddings, hosted
from shared.py.wide_events import log
from tests.helpers import captured_wide_event


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "production")


@pytest.fixture
def selfhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "selfhost")


@pytest.fixture
def hosted_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
    calls: list[tuple[str, object]] = []

    async def embed_documents(texts: list[str]) -> list[list[float]]:
        calls.append(("documents", list(texts)))
        return [[0.5] for _ in texts]

    async def embed_query(text: str) -> list[float]:
        calls.append(("query", text))
        return [0.25]

    monkeypatch.setattr(hosted, "embed_documents", embed_documents)
    monkeypatch.setattr(hosted, "embed_query", embed_query)
    return calls


@pytest.fixture
def local_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
    calls: list[tuple[str, object]] = []

    def embed_local_sync(texts: list[str]) -> list[list[float]]:
        calls.append(("documents", list(texts)))
        return [[0.1] for _ in texts]

    def embed_local_query_sync(text: str) -> list[float]:
        calls.append(("query", text))
        return [0.2]

    monkeypatch.setattr(embeddings, "embed_local_sync", embed_local_sync)
    monkeypatch.setattr(embeddings, "embed_local_query_sync", embed_local_query_sync)
    return calls


@pytest.mark.unit
class TestTheDeploymentPicksTheModel:
    @pytest.mark.usefixtures("cloud")
    def test_gaia_cloud_uses_the_hosted_model(self) -> None:
        assert embeddings.active_model() is HOSTED_EMBEDDING_MODEL

    @pytest.mark.usefixtures("selfhost")
    def test_self_host_uses_the_local_model(self) -> None:
        assert embeddings.active_model() is LOCAL_EMBEDDING_MODEL

    def test_the_two_models_never_share_a_vector_model_name(self) -> None:
        assert HOSTED_EMBEDDING_MODEL.name != LOCAL_EMBEDDING_MODEL.name

    @pytest.mark.usefixtures("cloud")
    async def test_cloud_embeds_through_openai_and_never_loads_the_local_model(
        self,
        hosted_calls: list[tuple[str, object]],
        local_calls: list[tuple[str, object]],
    ) -> None:
        assert await embeddings.embed_batch(["a", "b"]) == [[0.5], [0.5]]
        assert await embeddings.embed_query("q", interactive=True) == [0.25]

        assert hosted_calls == [("documents", ["a", "b"]), ("query", "q")]
        assert local_calls == []

    @pytest.mark.usefixtures("selfhost")
    async def test_self_host_embeds_locally_and_never_calls_openai(
        self,
        hosted_calls: list[tuple[str, object]],
        local_calls: list[tuple[str, object]],
    ) -> None:
        assert await embeddings.embed_batch(["a"]) == [[0.1]]
        assert await embeddings.embed_query("q") == [0.2]

        assert local_calls == [("documents", ["a"]), ("query", "q")]
        assert hosted_calls == []

    async def test_an_empty_batch_embeds_nothing(
        self,
        hosted_calls: list[tuple[str, object]],
        local_calls: list[tuple[str, object]],
    ) -> None:
        assert await embeddings.embed_batch([]) == []
        assert hosted_calls == local_calls == []


@pytest.mark.unit
class TestFailures:
    @pytest.mark.usefixtures("cloud")
    async def test_a_failed_save_embed_is_recorded_with_its_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def refused(texts: list[str]) -> list[list[float]]:
            raise hosted.HostedEmbeddingError("HTTP 401")

        monkeypatch.setattr(hosted, "embed_documents", refused)

        async with captured_wide_event() as event:
            with pytest.raises(hosted.HostedEmbeddingError):
                await embeddings.embed_batch(["fact"])

        (error,) = event["errors"]
        assert error["msg"] == "memory_embedding_failed"
        assert error["operation"] == "embed"
        assert error["model"] == HOSTED_EMBEDDING_MODEL.name
        assert error["batch_size"] == 1

    @pytest.mark.usefixtures("cloud")
    async def test_a_failed_interactive_query_is_recall_s_to_report_not_an_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded: list[str] = []
        monkeypatch.setattr(log, "error", lambda *a, **k: recorded.append("error"))

        async def unreachable(text: str) -> list[float]:
            raise httpx.ConnectError("openai down")

        monkeypatch.setattr(hosted, "embed_query", unreachable)

        with pytest.raises(httpx.ConnectError):
            await embeddings.embed_query("q", interactive=True)
        assert recorded == []

        with pytest.raises(httpx.ConnectError):
            await embeddings.embed_query("q")
        assert recorded == ["error"]

    @pytest.mark.parametrize("deployment", ["cloud", "selfhost"])
    async def test_an_interactive_query_gives_up_at_the_deadline(
        self, deployment: str, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        request.getfixturevalue(deployment)
        release = asyncio.Event()

        async def hung(text: str) -> list[float]:
            await release.wait()
            return [0.1]

        async def hung_thread(func: object, *args: object) -> list[float]:
            await release.wait()
            return [0.1]

        monkeypatch.setattr(hosted, "embed_query", hung)
        monkeypatch.setattr(asyncio, "to_thread", hung_thread)
        monkeypatch.setattr(embeddings, "INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS", 0.05)

        started = asyncio.get_running_loop().time()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(embeddings.embed_query("q", interactive=True), timeout=2)
        assert asyncio.get_running_loop().time() - started < 1


@pytest.mark.unit
class TestEveryEmbedFailureIsRecordedWithWhatWasAsked:
    """A save, a query and a rerank each name their operation, model and batch size when they fail."""

    @pytest.mark.parametrize(
        ("deployment", "call", "recorded"),
        [
            (
                "cloud",
                lambda: embeddings.embed_batch(["a", "b"]),
                ("embed", HOSTED_EMBEDDING_MODEL.name, 2),
            ),
            (
                "selfhost",
                lambda: embeddings.embed_batch(["a", "b"]),
                ("embed", LOCAL_EMBEDDING_MODEL.name, 2),
            ),
            (
                "cloud",
                lambda: embeddings.embed_query("q"),
                ("embed_query", HOSTED_EMBEDDING_MODEL.name, 1),
            ),
            (
                "selfhost",
                lambda: embeddings.embed_query("q"),
                ("embed_query", LOCAL_EMBEDDING_MODEL.name, 1),
            ),
            (
                "selfhost",
                lambda: embeddings.rerank("q", ["a", "b", "c"]),
                ("rerank", RERANKER_MODEL_NAME, 3),
            ),
        ],
        ids=["cloud-embed", "selfhost-embed", "cloud-query", "selfhost-query", "rerank"],
    )
    async def test_the_failure_names_the_operation_model_and_batch(
        self,
        deployment: str,
        call: Callable[[], Awaitable[object]],
        recorded: tuple[str, str, int],
        request: pytest.FixtureRequest,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        request.getfixturevalue(deployment)

        async def refused(*args: object) -> list[float]:
            raise httpx.ConnectError("down")

        def refused_sync(*args: object) -> list[float]:
            raise httpx.ConnectError("down")

        monkeypatch.setattr(hosted, "embed_documents", refused)
        monkeypatch.setattr(hosted, "embed_query", refused)
        monkeypatch.setattr(embeddings, "embed_local_sync", refused_sync)
        monkeypatch.setattr(embeddings, "embed_local_query_sync", refused_sync)
        monkeypatch.setattr(embeddings, "rerank_local_sync", refused_sync)

        async with captured_wide_event() as event:
            with pytest.raises(httpx.ConnectError):
                await call()

        (error,) = event["errors"]
        assert (error["operation"], error["model"], error["batch_size"]) == recorded
        assert error["error_type"] == "ConnectError"


@pytest.mark.unit
class TestTheLocalModel:
    @pytest.fixture
    def loader_kwargs(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        """Record what the loader hands fastembed, without loading ONNX."""
        calls: list[dict[str, Any]] = []
        monkeypatch.setattr(embeddings, "_local_model", None)

        def record_load(**kwargs: Any) -> MagicMock:
            calls.append(kwargs)
            return MagicMock()

        monkeypatch.setattr(embeddings, "TextEmbedding", record_load)
        return calls

    def test_a_baked_model_loads_from_the_image_without_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, loader_kwargs: list[dict[str, Any]]
    ) -> None:
        (tmp_path / LOCAL_EMBEDDING_MODEL.name).mkdir(parents=True)
        monkeypatch.setattr(embeddings, "BAKED_MODELS_DIR", str(tmp_path))

        embeddings._get_local_model()

        (call,) = loader_kwargs
        assert call["specific_model_path"] == str(tmp_path / LOCAL_EMBEDDING_MODEL.name)

    def test_a_model_missing_from_the_baked_dir_comes_from_the_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any, loader_kwargs: list[dict[str, Any]]
    ) -> None:
        (tmp_path / "some-org" / "other-model").mkdir(parents=True)
        monkeypatch.setattr(embeddings, "BAKED_MODELS_DIR", str(tmp_path))

        embeddings._get_local_model()

        (call,) = loader_kwargs
        assert call["specific_model_path"] is None
        assert call["cache_dir"] == MODEL_CACHE_DIR

    def test_the_loader_is_given_the_model_cache_and_onnx_limits(
        self, monkeypatch: pytest.MonkeyPatch, loader_kwargs: list[dict[str, Any]]
    ) -> None:
        monkeypatch.setattr(embeddings, "BAKED_MODELS_DIR", None)
        monkeypatch.setattr(embeddings, "MODEL_CACHE_DIR", "/models/cache")

        embeddings._get_local_model()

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
        embeddings._get_local_model()
        embeddings._get_local_model()

        assert len(loader_kwargs) == 1

    def test_passages_go_through_fastembed_in_bounded_batches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Fastembed's default 256 texts per pass materialized multi-GB activations (#918)."""
        model = MagicMock()
        model.embed.return_value = iter([])
        monkeypatch.setattr(embeddings, "_local_model", model)

        embeddings.embed_local_sync(["a", "b"])

        model.embed.assert_called_once_with(["a", "b"], batch_size=LOCAL_EMBEDDING_BATCH_TEXTS)


@pytest.mark.unit
class TestTheReranker:
    @pytest.mark.parametrize("deployment", ["cloud", "selfhost"])
    async def test_every_deployment_reranks_with_the_local_cross_encoder(
        self, deployment: str, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        request.getfixturevalue(deployment)
        seen: list[tuple[str, list[str]]] = []

        def rerank_local_sync(query: str, documents: list[str]) -> list[float]:
            seen.append((query, documents))
            return [0.9, 0.1]

        monkeypatch.setattr(embeddings, "rerank_local_sync", rerank_local_sync)

        assert await embeddings.rerank("q", ["a", "b"]) == [0.9, 0.1]
        assert seen == [("q", ["a", "b"])]

    async def test_no_documents_scores_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        called: list[str] = []

        def rerank_local_sync(query: str, documents: list[str]) -> list[float]:
            called.append(query)
            return []

        monkeypatch.setattr(embeddings, "rerank_local_sync", rerank_local_sync)

        assert await embeddings.rerank("q", []) == []
        assert called == []

    async def test_an_interactive_rerank_gives_up_at_the_deadline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        release = asyncio.Event()

        async def model_still_loading(func: object, *args: object) -> list[float]:
            await release.wait()
            return [0.1]

        monkeypatch.setattr(asyncio, "to_thread", model_still_loading)
        monkeypatch.setattr(embeddings, "INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS", 0.05)

        started = asyncio.get_running_loop().time()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(embeddings.rerank("q", ["d"], interactive=True), timeout=2)
        assert asyncio.get_running_loop().time() - started < 1
