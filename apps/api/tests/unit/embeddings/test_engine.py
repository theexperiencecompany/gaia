"""app.embeddings.engine: GAIA Cloud embeds with OpenAI, self-host with the local model."""

import asyncio
from collections.abc import Awaitable, Callable
import time
from types import SimpleNamespace
from typing import cast

import httpx
import pytest

from app.config.settings import settings
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_MODEL,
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


@pytest.mark.unit
@pytest.mark.usefixtures("cloud")
class TestHostedQueriesAreShared:
    async def test_concurrent_and_recent_callers_of_one_text_share_one_call(
        self, hosted_calls: list[tuple[str, object]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(hosted, "configured", lambda: True)
        embeddings.start_query_embedding("where do I live")

        first, second = await asyncio.gather(
            embeddings.embed_query("where do I live", interactive=True),
            embeddings.embed_query("where do I live"),
        )

        assert first == second == [0.25]
        assert await embeddings.embed_query("where do I live") == [0.25]
        assert hosted_calls == [("query", "where do I live")]

    async def test_a_different_text_is_its_own_call(
        self, hosted_calls: list[tuple[str, object]]
    ) -> None:
        await embeddings.embed_query("one")
        await embeddings.embed_query("two")

        assert hosted_calls == [("query", "one"), ("query", "two")]

    async def test_a_query_older_than_the_ttl_is_embedded_again(
        self, hosted_calls: list[tuple[str, object]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(embeddings, "QUERY_EMBEDDING_TTL_SECONDS", -1.0)

        await embeddings.embed_query("q")
        await embeddings.embed_query("q")

        assert hosted_calls == [("query", "q"), ("query", "q")]

    async def test_a_query_exactly_as_old_as_the_ttl_is_still_shared(
        self, hosted_calls: list[tuple[str, object]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(embeddings, "QUERY_EMBEDDING_TTL_SECONDS", 0.0)
        monkeypatch.setattr(
            embeddings,
            "time",
            SimpleNamespace(monotonic=lambda: 100.0, perf_counter=time.perf_counter),
        )

        await embeddings.embed_query("q")
        await embeddings.embed_query("q")

        assert hosted_calls == [("query", "q")]

    async def test_a_failed_embedding_is_not_served_to_the_next_caller(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outcomes: list[object] = [hosted.HostedEmbeddingError("HTTP 503"), [0.75]]

        async def flaky(text: str) -> list[float]:
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return cast(list[float], outcome)

        monkeypatch.setattr(hosted, "embed_query", flaky)

        with pytest.raises(hosted.HostedEmbeddingError):
            await embeddings.embed_query("q", interactive=True)
        assert await embeddings.embed_query("q", interactive=True) == [0.75]

    async def test_every_failed_embedding_is_reported_even_after_its_entry_aged_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        release = asyncio.Event()

        async def refused(text: str) -> list[float]:
            await release.wait()
            raise hosted.HostedEmbeddingError("HTTP 503")

        monkeypatch.setattr(hosted, "embed_query", refused)
        monkeypatch.setattr(embeddings, "QUERY_EMBEDDING_TTL_SECONDS", -1.0)

        async with captured_wide_event() as event:
            calls = [asyncio.create_task(embeddings.embed_query("q")) for _ in range(2)]
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(*calls, return_exceptions=True)

        assert len(event["warnings"]) == 2

    async def test_a_caller_that_gives_up_leaves_the_call_for_the_others(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        release = asyncio.Event()

        async def slow(text: str) -> list[float]:
            await release.wait()
            return [0.5]

        monkeypatch.setattr(hosted, "embed_query", slow)
        monkeypatch.setattr(embeddings, "INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS", 0.01)

        with pytest.raises(TimeoutError):
            await embeddings.embed_query("q", interactive=True)
        release.set()

        assert await embeddings.embed_query("q") == [0.5]

    async def test_a_message_the_turn_prep_could_not_embed_is_reported_once_as_a_warning(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def refused(text: str) -> list[float]:
            raise hosted.HostedEmbeddingError("HTTP 401")

        monkeypatch.setattr(hosted, "configured", lambda: True)
        monkeypatch.setattr(hosted, "embed_query", refused)

        async with captured_wide_event() as event:
            embeddings.start_query_embedding("q")
            await asyncio.sleep(0)
            await asyncio.sleep(0)

        (warning,) = event["warnings"]
        assert warning["msg"] == "Query embedding failed"
        assert warning["error_type"] == "HostedEmbeddingError"


@pytest.mark.unit
@pytest.mark.usefixtures("selfhost")
async def test_turn_prep_embeds_nothing_on_self_host(
    hosted_calls: list[tuple[str, object]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hosted, "configured", lambda: True)

    embeddings.start_query_embedding("q")
    await asyncio.sleep(0)

    assert hosted_calls == []
