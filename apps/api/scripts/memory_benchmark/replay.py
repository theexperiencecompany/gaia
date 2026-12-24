"""Make a memory benchmark cheap to repeat: every model and embedding call is answered from disk once paid for.

A cached call is keyed by everything that decides its answer, so an unchanged step costs
nothing on the next run and a changed prompt pays only for itself. Memory ids are random on
every run, so they are replaced by their order of appearance in the key and put back in the answer.
"""

from collections.abc import Awaitable, Callable, Iterable
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Self, TypeVar, override
from unittest.mock import patch

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult
import numpy as np
from pydantic import BaseModel

from app.agents.llm.client import ainvoke_structured_gemini, one_shot_route
from app.agents.llm.dev_lane import custom_lane_forced
from app.config.settings import settings
from app.constants.llm import LLMProviderName, ModelUse
from app.db.vector import memory_vectors
from app.embeddings import hosted
from app.memory import (
    context,
    extraction,
    ingestion,
    management,
    reconciliation,
    retrieval,
    user_time,
)
from app.memory.pg_store import memories
from app.models.payment_models import PlanType
from app.services.payments.payment_service import payment_service

#: Where paid-for answers are kept between runs, for every memory benchmark.
DEFAULT_CACHE_PATH = Path.home() / ".cache" / "gaia-memory-bench" / "replay.sqlite"

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class _Ready(BaseModel):
    ready: bool


class _ServedBy(BaseCallbackHandler):
    """Records the model that answered each call, which a failover makes another than the one asked."""

    def __init__(self) -> None:
        self.models: list[str] = []

    @override
    def on_llm_end(self, response: LLMResult, **_kwargs: object) -> None:
        for generation in response.generations[0]:
            if isinstance(generation, ChatGeneration) and isinstance(generation.message, AIMessage):
                self.models.append(str(generation.message.response_metadata.get("model_name")))


async def scored_model() -> str:
    """Return the model memory calls run on, after one real call proves it is the one that answers.

    Raises:
        SystemExit: when none is configured, or the app fails over from it (no credit, a dead key).
    """
    if custom_lane_forced():
        provider, model = LLMProviderName.CUSTOM, str(settings.DEV_LLM_MODEL)
    elif (route := one_shot_route(ModelUse.HELPER)) is not None:
        provider, model = route
    else:
        raise SystemExit("No provider can serve a memory model call; configure one first.")
    served = _ServedBy()
    await ainvoke_structured_gemini(
        _Ready,
        [HumanMessage(content="Set ready to true.")],
        label="memory_benchmark_preflight",
        config={**extraction._silent_config("0" * 24), "callbacks": [served]},
    )
    answered = served.models[-1]
    if not answered.rpartition("/")[2].startswith(model.rpartition("/")[2]):
        raise SystemExit(
            f"Memory calls are routed to {provider.value} {model}, but {answered} answered: the scores "
            f"would be {answered}'s. Fix the {provider.value} key, or unset it to score the next provider."
        )
    return model


_benchmark_now: ContextVar[datetime | None] = ContextVar("benchmark_now", default=None)

#: Every module that reads the clock to decide what a memory is worth now.
_CLOCKED_MODULES = (
    context,
    extraction,
    ingestion,
    management,
    memories,
    memory_vectors,
    reconciliation,
    retrieval,
    user_time,
)


class _BenchmarkClock(datetime):
    """The datetime class, except that now() is the running question's date when one is set."""

    @classmethod
    @override
    def now(cls, tz: tzinfo | None = None) -> Self:
        fixed = _benchmark_now.get()
        return super().now(tz) if fixed is None else cls.fromtimestamp(fixed.timestamp(), tz)


def benchmark_clock() -> ExitStack[bool | None]:
    """Let set_benchmark_now move the memory engine's clock while this is open."""
    patches = ExitStack()
    for module in _CLOCKED_MODULES:
        if hasattr(module, "datetime"):
            patches.enter_context(patch.object(module, "datetime", _BenchmarkClock))
    return patches


def set_benchmark_now(now: datetime) -> None:
    """Move the memory engine's clock, for the current task only.

    A dataset is years old: on today's clock everything in it that expires already has.
    """
    _benchmark_now.set(now)


def _number_ids(text: str) -> tuple[str, list[str]]:
    """Return text with each distinct id replaced by its order of appearance, and those ids."""
    ids: list[str] = list(dict.fromkeys(match.group() for match in _UUID.finditer(text)))
    order = {value: index for index, value in enumerate(ids)}
    return _UUID.sub(lambda match: f"<id-{order[match.group()]}>", text), ids


@dataclass
class ReplayCache:
    """Answers memory model calls and embeddings from path, asking for real only what it lacks."""

    path: Path
    model: str
    hits: int = 0
    misses: int = 0
    _db: sqlite3.Connection = field(init=False)

    def __post_init__(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.execute("CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY KEY, value BLOB)")

    def _get(self, key: str) -> bytes | None:
        rows = self._db.execute("SELECT value FROM answers WHERE key = ?", (key,)).fetchall()
        self.hits += len(rows)
        self.misses += not rows
        return bytes(rows[0][0]) if rows else None

    def _put(self, rows: Iterable[tuple[str, bytes]]) -> None:
        self._db.executemany("INSERT OR REPLACE INTO answers VALUES (?, ?)", list(rows))
        self._db.commit()

    async def _invoke(
        self,
        real: Callable[..., Awaitable[_ModelT | None]],
        output_model: type[_ModelT],
        messages: list[BaseMessage],
        *,
        operation: str,
        user_id: str,
    ) -> _ModelT | None:
        prompt, ids = _number_ids("\x1e".join(f"{m.type}\x1f{m.content}" for m in messages))
        schema = json.dumps(output_model.model_json_schema(), sort_keys=True)
        key = hashlib.sha256(f"{self.model}\x1d{schema}\x1d{prompt}".encode()).hexdigest()
        if (stored := self._get(key)) is not None:
            answer = stored.decode()
            for index, value in enumerate(ids):
                answer = answer.replace(f"<id-{index}>", value)
            return output_model.model_validate_json(answer)
        result = await real(output_model, messages, operation=operation, user_id=user_id)
        if result is not None:
            answer = result.model_dump_json()
            for index, value in enumerate(ids):
                answer = answer.replace(value, f"<id-{index}>")
            self._put([(key, answer.encode())])
        return result

    async def _embed(
        self, real: Callable[[list[str]], Awaitable[list[list[float]]]], texts: list[str]
    ) -> list[list[float]]:
        keys = [hashlib.sha256(f"embed\x1d{text}".encode()).hexdigest() for text in texts]
        found = {key: value for key in dict.fromkeys(keys) if (value := self._get(key)) is not None}
        missing = {key: text for key, text in zip(keys, texts, strict=True) if key not in found}
        if missing:
            vectors = await real(list(missing.values()))
            fresh = {
                key: np.asarray(vector, dtype=np.float32).tobytes()
                for key, vector in zip(missing, vectors, strict=True)
            }
            self._put(fresh.items())
            found |= fresh
        return [np.frombuffer(found[key], dtype=np.float32).tolist() for key in keys]

    def install(self) -> ExitStack[bool | None]:
        """Route the engine through the cache, and keep it off what a benchmark must not touch."""
        invoke, embed = extraction._invoke_structured, hosted.embed_documents

        async def _cached_invoke(
            output_model: type[_ModelT],
            messages: list[BaseMessage],
            *,
            operation: str,
            user_id: str,
        ) -> _ModelT | None:
            return await self._invoke(
                invoke, output_model, messages, operation=operation, user_id=user_id
            )

        async def _cached_documents(texts: list[str]) -> list[list[float]]:
            return await self._embed(embed, texts)

        async def _cached_query(text: str) -> list[float]:
            return (await self._embed(embed, [text]))[0]

        async def _pro(_user_id: str) -> PlanType:
            # The free plan's 50-fact cap would silently drop facts past it.
            return PlanType.PRO

        async def _nothing(*_args: object) -> None:
            """Stand in for the debounced document rewrite, which would bill after the run."""

        patches = ExitStack()
        patches.enter_context(patch.object(extraction, "_invoke_structured", _cached_invoke))
        patches.enter_context(patch.object(hosted, "embed_documents", _cached_documents))
        patches.enter_context(patch.object(hosted, "embed_query", _cached_query))
        patches.enter_context(patch.object(payment_service, "get_cached_plan_type", _pro))
        patches.enter_context(patch.object(ingestion, "schedule_consolidation", _nothing))
        patches.enter_context(
            patch.object(ingestion, "schedule_memory_vfs_sync", lambda _user_id: None)
        )
        patches.enter_context(benchmark_clock())
        return patches
