"""The model calls Langfuse saw, as token counts: where the ledger's lost folds and digests are read back from.

Before the recorder shipped, a history fold and a tool digest wrote no llm_calls row, but their
generations reached Langfuse whenever it was up. Its API returns each one with its whole prompt;
the prompt is read here only to tell a digest from the other calls of the tool node, then dropped.

Langfuse stored many calls two or three times: LangGraph gave a child run its parent's handler
beside its own, and each exported the call. The copies start within milliseconds of each other.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Iterable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json

import httpx
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.agents.context.slots import SUMMARY_SOURCE
from app.config.settings import settings
from app.constants.llm import HISTORY_FOLD_LABEL
from app.constants.llm_ledger import UNKNOWN_AGENT_NAME, LlmStep

_OBSERVATIONS = "/api/public/observations"
#: Every generation comes with its prompt, up to megabytes of it.
_PAGE_SIZE = 40
_TIMEOUT_SECONDS = 60.0
_ATTEMPTS = 4
#: Two calls with the same owner, model and counts are one call when they start this close together.
_COPY_WINDOW = timedelta(seconds=1)
#: How the digest's prompt has opened for as long as Langfuse has held one.
_DIGEST_PROMPT = "You compress tool outputs"
_OPENING_CHARS = 1_500

_FOLDS = {"lc_source": SUMMARY_SOURCE}
_TOOL_NODE = {"langgraph_node": "tools"}


@dataclass(frozen=True)
class SeenCall:
    """One generation, counts and identifiers only."""

    #: FOLD or DIGEST; None for any other call.
    step: LlmStep | None
    started_at: datetime
    ended_at: datetime
    model: str
    agent_name: str
    user_id: str | None
    thread_id: str | None
    input_tokens: int
    cached_tokens: int
    cache_write_tokens: int
    output_tokens: int
    reasoning_tokens: int


class _Metadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lc_source: str | None = None
    langgraph_node: str | None = None
    llm_label: str | None = None
    user_id: str | None = None
    thread_id: str | None = None


class _Generation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    started_at: datetime = Field(alias="startTime")
    ended_at: datetime | None = Field(default=None, alias="endTime")
    model: str | None = None
    usage: dict[str, int] | None = Field(default=None, alias="usageDetails")
    metadata: _Metadata | None = None
    prompt: JsonValue = Field(default=None, alias="input")

    def _tokens(self, kind: str) -> int:
        return sum(count for name, count in (self.usage or {}).items() if name.startswith(kind))

    def seen(self) -> SeenCall | None:
        """Return the call without its prompt; None for one that failed before it used anything."""
        usage, about = self.usage or {}, self.metadata or _Metadata()
        if self.ended_at is None or not self.model or not self._tokens("input"):
            return None
        step = self._step(about)
        return SeenCall(
            step=step,
            started_at=self.started_at,
            ended_at=self.ended_at,
            model=self.model,
            # A fold's row is named for what it is; its thread says whose history it was.
            agent_name=(
                HISTORY_FOLD_LABEL
                if step is LlmStep.FOLD
                else about.llm_label or UNKNOWN_AGENT_NAME
            ),
            user_id=about.user_id,
            thread_id=about.thread_id,
            input_tokens=self._tokens("input"),
            cached_tokens=usage.get("input_cache_read", 0),
            cache_write_tokens=usage.get("input_cache_creation", 0),
            output_tokens=self._tokens("output"),
            reasoning_tokens=usage.get("output_reasoning", 0),
        )

    def _step(self, about: _Metadata) -> LlmStep | None:
        if about.lc_source == SUMMARY_SOURCE:
            # A fold that carries its own label was made through ainvoke_llm, which wrote its row.
            return None if about.llm_label == HISTORY_FOLD_LABEL else LlmStep.FOLD
        if _DIGEST_PROMPT in json.dumps(self.prompt)[:_OPENING_CHARS]:
            return LlmStep.DIGEST
        return None


class _PageInfo(BaseModel):
    pages: int = Field(alias="totalPages")


class _Page(BaseModel):
    data: list[_Generation]
    meta: _PageInfo


def distinct(calls: Iterable[SeenCall]) -> Iterator[SeenCall]:
    """Yield each call once, oldest first, whatever number of copies Langfuse stored."""
    latest: dict[tuple[object, ...], datetime] = {}
    for call in sorted(calls, key=lambda call: call.started_at):
        same = (
            call.step,
            call.user_id,
            call.model,
            call.input_tokens,
            call.cached_tokens,
            call.output_tokens,
        )
        copied = latest.get(same)
        latest[same] = call.started_at
        if copied is None or call.started_at - copied > _COPY_WINDOW:
            yield call


class LangfuseCalls:
    """Reads generations over Langfuse's public API."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def lost(self, start: datetime, end: datetime) -> list[SeenCall]:
        """Return the folds and digests started in the window, each once."""
        found = [
            *await self._started_in(start, end, _FOLDS),
            *await self._started_in(start, end, _TOOL_NODE),
        ]
        return list(distinct(call for call in found if call.step is not None))

    async def around(self, start: datetime, end: datetime) -> list[SeenCall]:
        """Return every call started in the window, copies included."""
        return await self._started_in(start, end, {})

    async def _started_in(
        self, start: datetime, end: datetime, metadata: dict[str, str]
    ) -> list[SeenCall]:
        params: dict[str, str | int] = {
            "type": "GENERATION",
            "fromStartTime": _iso(start),
            "toStartTime": _iso(end),
            "limit": _PAGE_SIZE,
        }
        if metadata:
            params["filter"] = json.dumps(
                [
                    {
                        "type": "stringObject",
                        "column": "metadata",
                        "key": key,
                        "operator": "=",
                        "value": value,
                    }
                    for key, value in metadata.items()
                ]
            )
        calls: list[SeenCall] = []
        page, pages = 1, 1
        while page <= pages:
            got = await self._page({**params, "page": page})
            calls.extend(call for each in got.data if (call := each.seen()) is not None)
            page, pages = page + 1, got.meta.pages
        return calls

    @retry(
        retry=retry_if_exception_type(httpx.HTTPError),
        stop=stop_after_attempt(_ATTEMPTS),
        wait=wait_exponential(max=20),
        reraise=True,
    )
    async def _page(self, params: dict[str, str | int]) -> _Page:
        response = await self._client.get(_OBSERVATIONS, params=params)
        response.raise_for_status()
        return _Page.model_validate_json(response.content)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@asynccontextmanager
async def langfuse_calls() -> AsyncGenerator[LangfuseCalls]:
    """Open Langfuse with the app's own keys; exit 1 when they are not set."""
    host, public, secret = (
        settings.LANGFUSE_HOST,
        settings.LANGFUSE_PUBLIC_KEY,
        settings.LANGFUSE_SECRET_KEY,
    )
    if not (host and public and secret):
        raise SystemExit("LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY must be set")
    async with httpx.AsyncClient(
        base_url=host, auth=(public, secret), timeout=_TIMEOUT_SECONDS
    ) as client:
        yield LangfuseCalls(client)
