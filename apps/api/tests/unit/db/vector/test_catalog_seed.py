"""seed_catalog: an unreachable embedder degrades the seed loudly; any other failure raises."""

from collections.abc import Awaitable, Callable, Collection, Sequence
from unittest.mock import AsyncMock

from google.genai.errors import ClientError, ServerError
import httpx
from langchain_google_genai._common import GoogleGenerativeAIError
from langgraph.store.base import PutOp
import pytest

from app.db.vector import catalog_seed
from app.db.vector.catalog_seed import seed_catalog
from app.db.vector.catalog_store import CatalogStore, DocKey, SyncResult
from app.embeddings.hosted import HostedEmbeddingError
from tests.helpers import captured_wide_event


@pytest.fixture(autouse=True)
def _no_lock(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run the seed directly, recording the lock names asked for: the lock itself is proven where DistributedLock is tested."""
    lock_names: list[str] = []

    class _Lock:
        async def run_idempotent(self, work: Callable[[], Awaitable[None]]) -> None:
            await work()

    def _lock(name: str) -> _Lock:
        lock_names.append(name)
        return _Lock()

    monkeypatch.setattr(catalog_seed, "_seed_lock", _lock)
    return lock_names


class _StoreWithSync(CatalogStore):
    def __init__(self, stub: AsyncMock) -> None:
        super().__init__()
        self._stub = stub

    async def sync(
        self,
        desired: Sequence[PutOp],
        *,
        namespaces: Collection[str],
        keep: Callable[[DocKey], bool] = lambda _: False,
    ) -> SyncResult:
        result: SyncResult = await self._stub(desired, namespaces=namespaces, keep=keep)
        return result


def _store(sync: AsyncMock) -> CatalogStore:
    return _StoreWithSync(sync)


async def test_the_seed_syncs_the_namespaces_it_was_given(_no_lock: list[str]) -> None:
    sync = AsyncMock(return_value=SyncResult(upserted=3, deleted=1))
    desired = [PutOp(namespace=("gmail",), key="send", value={"description": "d"})]

    def keep(doc: DocKey) -> bool:
        return doc[1] == "kept"

    await seed_catalog(
        _store(sync), desired, namespaces=["gmail"], lock_name="gmail-lock", keep=keep
    )

    sync.assert_awaited_once_with(desired, namespaces=["gmail"], keep=keep)
    assert _no_lock == ["gmail-lock"]


@pytest.mark.parametrize(
    "failure",
    [HostedEmbeddingError("OpenAI: HTTP 503"), httpx.ConnectError("refused"), TimeoutError()],
)
async def test_an_unreachable_embedder_leaves_the_catalog_and_logs_an_error(
    failure: Exception,
) -> None:
    async with captured_wide_event() as event:
        await seed_catalog(
            _store(AsyncMock(side_effect=failure)), [], namespaces=["gmail"], lock_name="gmail"
        )

    assert [error["msg"] for error in event["errors"]] == [
        "[VECTOR] catalog seed could not embed; leaving it for the next retry"
    ]


def _gemini_error(cause: BaseException) -> GoogleGenerativeAIError:
    error = GoogleGenerativeAIError("Error embedding content")
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    "failure",
    [
        _gemini_error(httpx.ConnectError("refused")),
        _gemini_error(ServerError(503, {"error": {"message": "unavailable"}})),
        _gemini_error(ClientError(429, {"error": {"message": "quota"}})),
    ],
)
async def test_an_unreachable_gemini_embedder_leaves_the_catalog_and_logs_an_error(
    failure: Exception,
) -> None:
    async with captured_wide_event() as event:
        await seed_catalog(
            _store(AsyncMock(side_effect=failure)), [], namespaces=["gmail"], lock_name="gmail"
        )

    assert len(event["errors"]) == 1


async def test_a_gemini_refusal_propagates() -> None:
    refused = _gemini_error(ClientError(403, {"error": {"message": "bad key"}}))

    with pytest.raises(GoogleGenerativeAIError):
        await seed_catalog(
            _store(AsyncMock(side_effect=refused)), [], namespaces=["gmail"], lock_name="gmail"
        )


async def test_any_other_failure_propagates() -> None:
    with pytest.raises(RuntimeError, match="database is down"):
        await seed_catalog(
            _store(AsyncMock(side_effect=RuntimeError("database is down"))),
            [],
            namespaces=["gmail"],
            lock_name="gmail",
        )
