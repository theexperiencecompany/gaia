"""A long conversation keeps every worker call bounded and an early fact still usable (T3).

Real: the executor graph and its middleware (summarization folding past 64k, its archive
written to the workspace, the read tool reading it back, the loop guard, the finish gate),
150 delegations on one executor thread, and the workspace on a local directory standing in
for the JuiceFS mount. Replaced: the model (scripted, the summarizer included), the mount check
and the read tool's rate limit. Not exercised: summary quality, a real JuiceFS mount, comms
(whose 64k/128k fold predates this and is bounded by its own tests).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import re
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr
import pytest

from app.config.settings import settings
from app.constants.summarization import WORKER_CONTEXT_BUDGET_TOKENS
from tests.e2e._harness.graph_run import (
    FINISH_NODE,
    StreamingScriptedModel,
    ToolCall,
    call,
    executor_graph,
    run_graph,
)

pytestmark = pytest.mark.e2e

TURNS = 150
#: The turn that plants the fact, and the fact: a token nothing else in the run says.
FACT_TURN = 3
FACT = "ZX-4417-Q"
#: A worker call's context bound: the 64k fold trigger plus one tool output.
MAX_REQUEST_TOKENS = 94_000
#: Filler that makes each delegation's request about 1k tokens, so 150 of them pass the fold.
_FILLER = " ".join(f"detail-{i}" for i in range(400))
_ARCHIVE_PATH = re.compile(r"Full history archived at: (\S+?\.json)")
_SUMMARY_MARKER = "<messages>"


def _task(turn: int) -> str:
    if turn == FACT_TURN:
        return f"Turn {turn}: remember this code for later: {FACT}. {_FILLER}"
    if turn == TURNS:
        return "What was the code I gave you early in this conversation?"
    return f"Turn {turn}: note the weekly figures. {_FILLER}"


class _LongConversationExecutor(StreamingScriptedModel):
    """Does one read per delegation and finishes; on the last one it digs the code out of the archives."""

    _worker_tokens: list[int] = PrivateAttr(default_factory=list)
    _folds: int = PrivateAttr(default=0)
    _reads: list[str] = PrivateAttr(default_factory=list)

    def bind_tools(self, tools: Any, **kwargs: Any) -> _LongConversationExecutor:
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        self._prompts.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    def _reply(self, messages: list[BaseMessage]) -> AIMessage:
        if len(messages) == 1 and _SUMMARY_MARKER in str(messages[0].content):
            self._folds += 1
            return AIMessage(content="Summary: the user shared weekly figures each turn.")
        self._worker_tokens.append(count_tokens_approximately(messages))
        turn = len(self._worker_tokens)
        last = messages[-1]
        request = next(
            str(m.content)
            for m in reversed(messages)
            if str(m.content).startswith(("Turn", "What"))
        )
        if not request.startswith("What"):
            if isinstance(last, ToolMessage):
                return AIMessage(content="", tool_calls=[_done("Noted.", turn)])
            return AIMessage(
                content="", tool_calls=[call("read_manual", {"topic": "goals"}, f"m{turn}")]
            )
        if isinstance(last, ToolMessage) and FACT in str(last.content):
            return AIMessage(content="", tool_calls=[_done(f"The code was {FACT}.", turn)])
        source = str(last.content) if isinstance(last, ToolMessage) else _all_text(messages)
        path = next(p for p in reversed(_ARCHIVE_PATH.findall(source)) if p not in self._reads)
        self._reads.append(path)
        return AIMessage(content="", tool_calls=[call("read", {"path": path}, f"r{turn}")])


def _done(result: str, turn: int) -> ToolCall:
    return call("finish_task", {"result": result, "outcome": "done"}, f"f{turn}")


def _all_text(messages: list[BaseMessage]) -> str:
    return "\n".join(str(m.content) for m in messages)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Put the workspace on a local directory, as the JuiceFS mount would hold it."""
    monkeypatch.setattr(settings, "JUICEFS_HOST_MOUNT_PATH", str(tmp_path))
    with (
        patch("app.services.storage.juicefs._is_mounted", lambda: True),
        patch("app.decorators.rate_limiting._enforce_feature_limit", AsyncMock()),
    ):
        yield tmp_path


async def test_a_long_conversation_stays_bounded_and_keeps_an_early_fact(workspace: Path) -> None:
    model = _LongConversationExecutor(responses=[AIMessage(content="unused")])
    async with executor_graph([], model=model) as graph:
        for turn in range(1, TURNS + 1):
            run = await run_graph(
                graph,
                _task(turn),
                thread_id="long-chat",
                root_request_id=f"request-{turn}",
                stream_id=f"long-chat-{turn}",
                conversation_id="long-chat",
                recursion_limit=40,
            )
            assert run.error is None, f"turn {turn} did not finish: {run.error}"

    assert model._folds > 0, "the conversation never folded, so its bound was not exercised"
    assert max(model._worker_tokens) <= MAX_REQUEST_TOKENS
    assert max(model._worker_tokens) > WORKER_CONTEXT_BUDGET_TOKENS // 2
    assert run.results_from(FINISH_NODE) == [f"The code was {FACT}."]
    assert model._reads, "the early fact was answered without reading the archive"
    assert FACT not in _all_text(model.prompts[-1][:-1]), "the fact was never folded away"
