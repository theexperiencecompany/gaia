"""Brutal behavior tests for WorkspaceCompactionMiddleware.

This middleware is what makes "large tool output is stored in the VFS" real:
oversized tool results are offloaded to /workspace/sessions/<conv>/tool_outputs/
and replaced inline with a preview + path. It had no tests. We mock the one
boundary (write_session_file → JuiceFS) and exercise the real decision and
persistence logic.
"""

import asyncio
import json
import re as _re
from types import SimpleNamespace
from typing import TypedDict, cast
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models import BaseChatModel, LanguageModelInput, LanguageModelLike
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langchain_core.runnables.config import set_config_context
from langgraph.types import Command
import pytest

from app.agents.middleware import compaction as cm
from app.agents.middleware.compaction import (
    COMPACTION_TRUNCATED_MARKER,
    CompactionPolicy,
    OffloadFmt,
    ToolOutput,
    ToolRules,
    Workspace,
    WorkspaceCompactionMiddleware,
    _CompactionTarget,
    _offload_kwargs,
    _stub_spill_message,
    _summarize_output,
    _summarized_compact_message,
    _summary_input_sample,
    should_compact_output,
)
from app.agents.workspace.offload import read_offload
from app.constants.llm import LANE_FIELD_ID, OPENAI_AGENT_MODEL_NAME, LLMProviderName
from app.constants.offload import OFFLOAD_KEY
from app.constants.summarization import (
    COMPACTION_FALLBACK_HEAD_CHARS,
    COMPACTION_FALLBACK_TAIL_CHARS,
    COMPACTION_SUMMARY_MAX_CHARS,
    COMPACTION_SUMMARY_TIMEOUT_SECONDS,
    MIN_COMPACTION_SIZE,
)
from app.services.storage import JuiceFSUnavailable
from tests._harness.waits import never
from tests.helpers import create_fake_llm, last_await, present, state_graph


class _StubLog:
    """Records warning/error payloads; other levels are swallowed."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict]] = []

    def warning(self, msg: str, **kw):
        self.records.append((msg, kw))

    def error(self, msg: str, **kw):
        self.records.append((msg, kw))

    def info(self, *a, **k):
        pass

    def debug(self, *a, **k):
        pass

    def set(self, *a, **k):
        pass


from tests.helpers import tool_call_request

WROTE = (
    "/mnt/jfs/users/u1/sessions/conv1/tool_outputs/x.json",
    "/workspace/sessions/conv1/tool_outputs/x.json",
)


def _request() -> ToolCallRequest:
    return tool_call_request(
        {"name": "search", "id": "call_1", "args": {"q": "foo"}},
        configurable={"user_id": "u1", "vfs_session_id": "conv1"},
        state={"messages": []},
    )


def _tool_msg(content: str, name: str = "search") -> ToolMessage:
    return ToolMessage(content=content, tool_call_id="call_1", name=name)


def _decide(
    mw: WorkspaceCompactionMiddleware, msg: ToolMessage, tool_name: str, usage: float
) -> tuple[bool, str]:
    """Run the middleware's compaction decision the way awrap_tool_call does.

    The decide logic now lives in the module-level should_compact_output; the
    middleware only supplies its config and derives the per-tool flags. This
    mirrors that derivation so the behavioral assertions stay identical.
    """
    return should_compact_output(
        str(msg.content),
        usage,
        CompactionPolicy(
            max_output_chars=mw.max_output_chars,
            compaction_threshold=mw.compaction_threshold,
            always_persist=tool_name in mw.always_persist_tools,
            excluded=tool_name in mw.excluded_tools,
        ),
    )


class TestShouldCompact:
    def test_excluded_tool_never_compacts_even_when_huge(self) -> None:
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=100,
            tool_rules=ToolRules(excluded={"bash"}),
        )
        ok, reason = _decide(mw, _tool_msg("x" * 50_000, "bash"), "bash", 0.99)
        assert ok is False and reason == ""

    def test_small_output_is_left_inline(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        ok, _ = _decide(mw, _tool_msg("x" * (MIN_COMPACTION_SIZE - 1)), "search", 0.0)
        assert ok is False

    def test_large_single_output_compacts(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        ok, reason = _decide(mw, _tool_msg("x" * 1500), "search", 0.0)
        assert ok is True
        assert "large_output" in reason and "1500" in reason

    def test_context_pressure_compacts_mid_size_output(self) -> None:
        mw = WorkspaceCompactionMiddleware(compaction_threshold=0.5, max_output_chars=100_000)
        # between MIN and max, but context usage over threshold
        ok, reason = _decide(mw, _tool_msg("y" * 600), "search", 0.73)
        assert ok is True
        assert "context_threshold" in reason

    def test_always_persist_tool_compacts_even_when_tiny(self) -> None:
        mw = WorkspaceCompactionMiddleware(
            tool_rules=ToolRules(always_persist=["search"]),
        )
        ok, reason = _decide(mw, _tool_msg("tiny"), "search", 0.0)
        assert ok is True and reason == "always_persist_tool"

    @pytest.mark.parametrize(
        ("count", "expected"),
        [(3, (False, "")), (4, (True, "record_limit (4 records)"))],
        ids=["at_limit", "one_over"],
    )
    def test_a_record_limit_spills_only_past_its_count(
        self, count: int, expected: tuple[bool, str]
    ) -> None:
        content = json.dumps({"data": [{"i": i} for i in range(count)]})

        decision = should_compact_output(
            content,
            0.0,
            CompactionPolicy(
                max_output_chars=10_000,
                compaction_threshold=1.0,
                always_persist=False,
                excluded=False,
                max_records=3,
            ),
        )

        assert decision == expected

    def test_excluded_beats_always_persist(self) -> None:
        # excluded is checked first; a tool in both lists must NOT compact
        mw = WorkspaceCompactionMiddleware(
            tool_rules=ToolRules(always_persist=["search"], excluded={"search"}),
        )
        ok, reason = _decide(mw, _tool_msg("x" * 9999), "search", 0.99)
        assert ok is False and reason == ""


class TestContextUsage:
    def test_no_state_is_zero(self) -> None:
        mw = WorkspaceCompactionMiddleware()
        request = tool_call_request({"name": "search", "id": "call_1", "args": {}})
        assert mw._get_context_usage(request) == pytest.approx(0.0)

    def test_usage_is_capped_at_one(self) -> None:
        mw = WorkspaceCompactionMiddleware(context_window=1000)
        msgs = [_tool_msg("z" * 8000)]  # 8000 chars // 4 = 2000 tokens > window
        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}}, state={"messages": msgs}
        )
        usage = mw._get_context_usage(request)
        assert usage == pytest.approx(1.0)

    @pytest.mark.regression
    def test_usage_is_measured_against_the_run_models_price_tier(self) -> None:
        """Regression: measured against a 1M window, compaction let gpt-6-luna runs cross 272K."""
        mw = WorkspaceCompactionMiddleware(context_window=1_000_000)
        msgs = [_tool_msg("z" * 4 * 136_000)]  # 136K tokens: half of gpt-6-luna's 272K tier
        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={
                LANE_FIELD_ID: {
                    "provider": LLMProviderName.OPENAI,
                    "model": OPENAI_AGENT_MODEL_NAME,
                    "reasoning": None,
                    "provider_pin": None,
                    "max_input_tokens": 1_000_000,
                }
            },
            state={"messages": msgs},
        )

        assert mw._get_context_usage(request) == pytest.approx(0.5, abs=0.01)


class TestAwrapToolCall:
    async def test_large_output_is_offloaded_and_recoverable(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        big = json.dumps([{"i": i} for i in range(500)])
        request = _request()

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            return_value=WROTE,
        ) as mock_write:
            result = await mw.awrap_tool_call(request, handler)

        # offloaded JSON binds the mining tools via a Command carrying the message
        assert isinstance(result, Command)
        assert result.update["selected_tool_ids"] == ["query_json", "grep"]
        message = result.update["messages"][0]
        # inline message shrank to a pointer; full payload written under tool_outputs/
        assert "stored at:" in message.content
        assert WROTE[1] in message.content
        assert message.additional_kwargs["compacted"] is True
        assert message.additional_kwargs["compaction_strategy"] == "workspace_spill"
        assert message.additional_kwargs["workspace_path"] == WROTE[1]
        rel_path = last_await(mock_write).kwargs["relative_path"]
        assert rel_path.startswith("tool_outputs/") and rel_path.endswith(".json")
        # the FULL raw content is what gets persisted (recoverable and mineable
        # by query_json/grep), not the preview or a metadata wrapper
        assert last_await(mock_write).kwargs["content"] == big

    @pytest.mark.regression
    async def test_compaction_keeps_the_tool_messages_artifact(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        big = json.dumps([{"i": i} for i in range(500)])
        artifact = {"activated_integration": "gmail"}
        original = ToolMessage(
            content=big,
            tool_call_id="call_1",
            name="execute",
            artifact=artifact,
        )

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return original

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            return_value=WROTE,
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert isinstance(result, Command)
        compacted = result.update["messages"][0]
        assert compacted.name == "execute"
        assert compacted.artifact == artifact

    async def test_small_output_passes_through_untouched(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        original = _tool_msg("small result")

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return original

        with patch(
            "app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock
        ) as mock_write:
            result = await mw.awrap_tool_call(_request(), handler)

        assert result is original
        mock_write.assert_not_awaited()

    async def test_missing_mount_compacts_in_context_instead_of_skipping(self) -> None:
        """JuiceFS down must still compact: truncate in context rather than return the full output unchanged."""
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        big = "HEAD" + ("x" * 200_000) + "TAIL"

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=JuiceFSUnavailable("no mount"),
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert isinstance(result, ToolMessage)
        assert len(result.content) < len(big) / 10
        assert result.text.startswith(COMPACTION_TRUNCATED_MARKER)
        assert "HEAD" in result.content and "TAIL" in result.content
        assert result.additional_kwargs["compacted"] is True
        assert result.additional_kwargs["compaction_strategy"] == "in_context_truncation"
        assert result.additional_kwargs["original_length"] == len(big)
        # no file was written, so nothing to mine — the offload marker must be absent
        assert OFFLOAD_KEY not in result.additional_kwargs

    async def test_fallback_keeps_output_under_the_char_budget(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        big = "x" * 500_000

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=JuiceFSUnavailable("no mount"),
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        budget = COMPACTION_FALLBACK_HEAD_CHARS + COMPACTION_FALLBACK_TAIL_CHARS
        # marker + elision note add a bounded, content-independent overhead
        assert isinstance(result, ToolMessage)
        assert len(result.content) < budget + 500

    async def test_fallback_leaves_output_already_under_budget_alone(self) -> None:
        """Nothing to reclaim below the budget — the original must pass through."""
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        small = "x" * (MIN_COMPACTION_SIZE + 10)
        original = _tool_msg(small)

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return original

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=JuiceFSUnavailable("no mount"),
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert result is original

    async def test_fallback_preserves_error_status(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        failed = ToolMessage(
            content="boom " * 100_000, tool_call_id="call_1", name="search", status="error"
        )

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return failed

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=JuiceFSUnavailable("no mount"),
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert isinstance(result, ToolMessage)
        assert result.status == "error"
        assert result.additional_kwargs["compaction_strategy"] == "in_context_truncation"

    async def test_fallback_fires_when_the_spill_fails_for_any_reason(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        big = "x" * 200_000

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=OSError("disk exploded"),
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert isinstance(result, ToolMessage)
        assert result.additional_kwargs["compaction_strategy"] == "in_context_truncation"

    async def test_media_blocks_still_skip_compaction_without_a_workspace(self) -> None:
        """Inline media is the payload; it must not be truncated by the fallback."""
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        blocks: list[str | dict[str, object]] = [
            {"type": "text", "text": "here is the screenshot"},
            {"type": "image", "source": {"type": "base64", "data": "A" * 100_000}},
        ]
        original = ToolMessage(content=blocks, tool_call_id="call_1", name="search")

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return original

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=JuiceFSUnavailable("no mount"),
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert result is original

    async def test_non_tool_message_result_passes_through(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1)
        sentinel = SimpleNamespace(kind="command")  # not a ToolMessage

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return sentinel

        with patch(
            "app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock
        ) as mock_write:
            result = await mw.awrap_tool_call(_request(), handler)

        assert result is sentinel
        mock_write.assert_not_awaited()

    async def test_missing_user_id_compacts_in_context(self) -> None:
        """No workspace identity means no spill target — compact in context."""
        mw = WorkspaceCompactionMiddleware(max_output_chars=10)
        big = "x" * 200_000
        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={},  # no user_id
            state={"messages": []},
        )

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock
        ) as mock_write:
            result = await mw.awrap_tool_call(request, handler)

        assert isinstance(result, ToolMessage)
        assert result.text.startswith(COMPACTION_TRUNCATED_MARKER)
        assert len(result.content) < len(big) / 10
        assert result.additional_kwargs["compaction_strategy"] == "in_context_truncation"
        mock_write.assert_not_awaited()


class TestSummary:
    def test_json_list_preview_reports_count(self) -> None:
        summary = _summarize_output(json.dumps([{"i": i} for i in range(42)]), "search")
        assert "Returned 42 items" in summary

    def test_json_dict_preview_reports_keys(self) -> None:
        summary = _summarize_output(json.dumps({"a": 1, "b": 2}), "fetch")
        assert "keys" in summary and "fetch" in summary

    def test_an_enveloped_record_list_previews_its_first_three_records(self) -> None:
        content = json.dumps({"ok": True, "data": [{"i": i} for i in range(5)]})

        assert _summarize_output(content, "t") == (
            '[t] Returned 5 records (alongside {"ok": true}). '
            'Preview: [{"i": 0}, {"i": 1}, {"i": 2}]...'
        )

    def test_an_enveloped_record_preview_is_capped_at_200_chars(self) -> None:
        records = [{"i": "x" * 100} for _ in range(3)]

        summary = _summarize_output(json.dumps({"data": records}), "t")

        preview = summary.split("Preview: ", 1)[1]
        assert preview == json.dumps(records)[:200] + "..."

    def test_plain_text_is_truncated(self) -> None:
        summary = _summarize_output("z" * 2000, "bash")
        assert summary.endswith("...")
        assert len(summary) < 2000


class _BrokenModel(BaseChatModel):
    """Stands in for an unreachable summarizer endpoint."""

    @property
    def _llm_type(self) -> str:
        return "broken"

    def _generate(self, *a, **k):
        raise NotImplementedError

    async def _agenerate(self, messages, stop=None, run_manager=None, **k):
        raise RuntimeError("endpoint down")


class _SilentModel:
    """Stands in for an endpoint that never answers."""

    ainvoke = staticmethod(never)


_DIGEST_CAPTURE: dict = {"messages": None}


class _RecordingDigestModel(BaseChatModel):
    """Captures the prompt messages and returns a stripped-ready reply."""

    @property
    def _llm_type(self) -> str:
        return "recording"

    def _generate(self, *a, **k):
        raise NotImplementedError

    async def _agenerate(self, messages, stop=None, run_manager=None, **k):
        _DIGEST_CAPTURE["messages"] = messages
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="  ok  "))])


class _OverCapDigestModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "overcap"

    def _generate(self, *a, **k):
        raise NotImplementedError

    async def _agenerate(self, messages, stop=None, run_manager=None, **k):
        return ChatResult(
            generations=[
                ChatGeneration(message=AIMessage(content="y" * (COMPACTION_SUMMARY_MAX_CHARS + 10)))
            ]
        )


class _InstantDigestModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "instant"

    def _generate(self, *a, **k):
        raise NotImplementedError

    async def _agenerate(self, messages, stop=None, run_manager=None, **k):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="fast"))])


class TestLLMSummary:
    """The digest tier: the LLM summary IS the compacted payload.

    The JuiceFS pointer is an optional add-on, never a requirement (issue #916).
    """

    def _mw(self, llm: object) -> WorkspaceCompactionMiddleware:
        return WorkspaceCompactionMiddleware(
            max_output_chars=1000, summary_llm=cast("LanguageModelLike", llm)
        )

    @staticmethod
    def _request_without_identity() -> ToolCallRequest:
        return tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={},
            state={"messages": []},
        )

    async def test_digest_stands_alone_without_a_workspace(self) -> None:
        """No user/conversation id: the summary alone must carry the substance, not lossy truncation."""
        mw = self._mw(create_fake_llm(["Found 3000 rows; all status=shipped."]))
        big = json.dumps([{"row": i, "status": "shipped"} for i in range(1500)])

        async def handler(_req):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock
        ) as mock_write:
            result = await mw.awrap_tool_call(self._request_without_identity(), handler)

        mock_write.assert_not_awaited()
        assert isinstance(result, ToolMessage)
        assert "Found 3000 rows; all status=shipped." in result.content
        assert len(result.content) < len(big) / 10
        assert result.additional_kwargs["compacted"] is True
        assert result.additional_kwargs["compaction_strategy"] == "llm_summary"
        # nothing spilled, so there is no file to mine and no marker to bind on
        assert OFFLOAD_KEY not in result.additional_kwargs

    async def test_digest_with_spill_keeps_pointer_and_binds_miners(self) -> None:
        mw = self._mw(create_fake_llm(["Digest: 500 records, ids 0-499."]))
        big = json.dumps([{"i": i} for i in range(500)])

        async def handler(_req):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            return_value=WROTE,
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        # the offload marker must still bind query_json/grep — lossless recovery
        # survives even though the agent no longer NEEDS the file
        assert isinstance(result, Command)
        message = result.update["messages"][0]
        assert "Digest: 500 records, ids 0-499." in message.content
        assert WROTE[1] in message.content
        assert message.additional_kwargs["compaction_strategy"] == "llm_summary_workspace_spill"
        assert message.additional_kwargs["workspace_path"] == WROTE[1]

    async def test_digest_failure_degrades_to_legacy_spill_body_without_double_write(
        self,
    ) -> None:
        """Summarizer unreachable but workspace exists: keep the preview-plus-pointer body, write raw output ONCE."""
        mw = self._mw(_BrokenModel())
        big = "x" * 5000

        async def handler(_req):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            return_value=WROTE,
        ) as mock_write:
            result = await mw.awrap_tool_call(_request(), handler)

        assert mock_write.await_count == 1
        assert isinstance(result, Command)
        message = result.update["messages"][0]
        assert "stored at:" in message.content
        assert message.additional_kwargs["compaction_strategy"] == "workspace_spill"

    async def test_digest_failure_without_a_workspace_truncates_in_context(self) -> None:
        mw = self._mw(_BrokenModel())
        big = "HEAD" + ("x" * 200_000) + "TAIL"

        async def handler(_req):
            return _tool_msg(big)

        with patch("app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock):
            result = await mw.awrap_tool_call(self._request_without_identity(), handler)

        assert isinstance(result, ToolMessage)
        assert result.text.startswith(COMPACTION_TRUNCATED_MARKER)
        assert result.additional_kwargs["compaction_strategy"] == "in_context_truncation"

    async def test_empty_digest_falls_back(self) -> None:
        mw = self._mw(create_fake_llm(["   "]))
        big = "y" * 200_000

        async def handler(_req):
            return _tool_msg(big)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            return_value=WROTE,
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert isinstance(result, Command)
        message = result.update["messages"][0]
        assert message.additional_kwargs["compaction_strategy"] == "workspace_spill"

    async def test_digest_is_hard_capped_even_when_the_model_rambles(self) -> None:
        rambler = create_fake_llm(["z" * 50_000])
        mw = self._mw(rambler)
        big = "x" * 5000

        async def handler(_req):
            return _tool_msg(big)

        with patch("app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock):
            result = await mw.awrap_tool_call(self._request_without_identity(), handler)

        assert isinstance(result, ToolMessage)
        # digest cap + strategy header + truncation suffix stay bounded
        assert len(result.content) < COMPACTION_SUMMARY_MAX_CHARS + 300

    async def test_slow_endpoint_times_out_and_falls_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.agents.middleware.compaction.COMPACTION_SUMMARY_TIMEOUT_SECONDS", 0.05
        )
        mw = self._mw(_SilentModel())
        big = "x" * 200_000

        async def handler(_req):
            return _tool_msg(big)

        with patch("app.agents.middleware.compaction.write_session_file", new_callable=AsyncMock):
            result = await mw.awrap_tool_call(self._request_without_identity(), handler)

        assert isinstance(result, ToolMessage)
        assert result.additional_kwargs["compaction_strategy"] == "in_context_truncation"

    def test_summary_input_sample_keeps_head_and_tail(self) -> None:
        sampled = _summary_input_sample("A" * 50_000 + "MIDDLE" + "Z" * 50_000)
        assert sampled.startswith("AAAA")
        assert sampled.endswith("ZZZZ")
        assert "middle chars omitted" in sampled
        assert len(sampled) < 40_000

    def test_summary_input_sample_passes_short_content_through(self) -> None:
        short = "compact already"
        assert _summary_input_sample(short) == short

    def test_summary_input_sample_boundary_is_inclusive(self) -> None:
        """Len == head+tail passes through untouched; one more char splits."""
        from app.constants.summarization import (
            COMPACTION_SUMMARY_INPUT_HEAD_CHARS as HEAD,
            COMPACTION_SUMMARY_INPUT_TAIL_CHARS as TAIL,
        )

        at_limit = "A" * (HEAD + TAIL)
        assert _summary_input_sample(at_limit) == at_limit

        content = "A" * HEAD + "M" + "Z" * TAIL
        expected = f"{'A' * HEAD}\n[... 1 middle chars omitted from this sample ...]\n{'Z' * TAIL}"
        assert _summary_input_sample(content) == expected


class TestDigestComposition:
    """Pin the digest message's exact observable pieces.

    Header, pointer wording per format, kwargs fields, status passthrough, kwargs merging.
    """

    def _build(self, *, fmt="json", spilled=True, status="success", extra=None):
        path = WROTE[1]
        msg = _summarized_compact_message(
            _CompactionTarget(
                content_str="z" * 9000,
                tool_name="search",
                tool_call_id="call_1",
                reason="large_output (9000 chars)",
                status=status,
                existing_additional_kwargs=extra or {},
            ),
            summary="the digest",
            spilled=(fmt, path) if spilled else None,
        )
        return msg

    def test_header_carries_tool_and_reason(self) -> None:
        assert self._build().content.startswith(
            "[search compacted: large_output (9000 chars)] the digest"
        )

    def test_json_pointer_offers_query_json_and_grep(self) -> None:
        body = self._build(fmt="json").content
        assert "query_json/grep" in body
        # a corrupted wording must fail this test, not hide inside a substring
        assert "XXquery_json/grepXX" not in body
        assert (
            "mine it with `query_json` (filter/group_count_by/count_only) or `grep`"
            ". Only to ACT on many matches"
        ) in body

    def test_jsonl_pointer_also_offers_query_json(self) -> None:
        body = self._build(fmt="jsonl").content
        assert "query_json/grep" in body
        assert (
            "mine it with `query_json` (filter/group_count_by/count_only) or `grep`"
            ". Only to ACT on many matches"
        ) in body

    @pytest.mark.parametrize("fmt", ["json", "jsonl", "text"])
    def test_pointer_leads_with_the_one_script_path(self, fmt: str) -> None:
        body = self._build(fmt=fmt).text
        assert "ONE `bash` script" in body
        assert "gaia.execute" in body
        assert body.index("ONE `bash` script") < body.index("single lookup")
        # The script reads the spilled file itself, so the instruction names it.
        assert f"loads {WROTE[1]}, filters it" in body

    def test_text_pointer_offers_grep_only(self) -> None:
        body = self._build(fmt="text").content
        # exact word: "XXgrepXX" (a corrupted wording) contains "grep" too

        assert _re.search(r"(?<!X)grep(?!X)", body)
        assert "query_json" not in body
        assert "mine it with `grep`. Only to ACT on many matches" in body
        assert f"saved at {WROTE[1]}. If the digest missed" in body

    def test_pointer_reports_size_in_kb(self) -> None:
        assert f"{9000 / 1024:.1f} KB" in self._build(spilled=True).content

    def test_no_spill_means_no_pointer_line(self) -> None:
        assert "saved at" not in self._build(spilled=False).content

    def test_kwargs_fields(self) -> None:
        kw = self._build(spilled=False).additional_kwargs
        assert kw["original_length"] == 9000
        assert kw["compaction_reason"] == "large_output (9000 chars)"
        assert kw["compacted"] is True
        assert kw["compaction_strategy"] == "llm_summary"

    def test_spilled_kwargs_add_path_and_strategy(self) -> None:
        kw = self._build(spilled=True).additional_kwargs
        assert kw["workspace_path"] == WROTE[1]
        assert kw["compaction_strategy"] == "llm_summary_workspace_spill"

    def test_error_status_survives_the_digest(self) -> None:
        assert self._build(status="error").status == "error"

    def test_message_fields_carry_the_tool_and_format(self) -> None:
        msg = self._build(fmt="json")
        # the ToolMessage name routes the reply back to the right tool call
        assert msg.name == "search"
        info = read_offload(msg)
        assert info is not None and info["fmt"] == "json"
        assert info["producer"] == "search"
        assert f"{9000 / 1024:.1f} KB" in msg.content  # 1024, not 1025

    def test_existing_additional_kwargs_are_preserved(self) -> None:
        kw = self._build(extra={"custom": "keep"}).additional_kwargs
        assert kw["custom"] == "keep"

    def test_builder_uses_summary_verbatim(self) -> None:
        """Capping happens in _llm_summarize_output; the builder renders as-is."""

        msg = _summarized_compact_message(
            _CompactionTarget(
                content_str="x",
                tool_name="t",
                tool_call_id="c",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            summary="a" * 500,
            spilled=None,
        )
        assert "a" * 500 in msg.content

    def test_summarized_pointer_lists_record_fields(self) -> None:
        content = json.dumps({"data": [{"from": "a@x.com", "subject": "hi"}]})
        msg = _summarized_compact_message(
            _CompactionTarget(
                content_str=content,
                tool_name="t",
                tool_call_id="c",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            summary="the digest",
            spilled=("jsonl", "/w/t.jsonl"),
        )
        assert str(msg.content).split("saved at /w/t.jsonl.", 1)[1].split("If the digest")[0] == (
            " Record fields: from, subject. "
        )

    def test_an_enveloped_record_list_keeps_its_envelope_fields_beside_the_digest(
        self,
    ) -> None:
        content = json.dumps(
            {"fetched_at": "2026-11-04T10:00:00Z", "truncated": True, "data": [{"i": 1}]}
        )

        msg = _summarized_compact_message(
            _CompactionTarget(
                content_str=content,
                tool_name="t",
                tool_call_id="c",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            summary="the digest",
            spilled=("jsonl", "/w/t.jsonl"),
        )

        assert msg.text.startswith(
            "[t compacted: r] the digest\n\n"
            '[Envelope fields: {"fetched_at": "2026-11-04T10:00:00Z", "truncated": true}]\n\n'
        )
        assert str(msg.content).split("saved at /w/t.jsonl.", 1)[1].split("If the digest")[0] == (
            " Record fields: i. "
        )


class TestOffloadKwargsFields:
    def test_every_field_is_set_from_the_inputs(self) -> None:
        info = _offload_kwargs(
            sandbox_path="/w/x.json", fmt="json", content_str="héllo", tool_name="t"
        )
        assert info["path"] == "/w/x.json"
        # utf-8 byte count, not char count: é is two bytes
        assert info["bytes"] == 6
        assert info["fmt"] == "json"
        assert info["producer"] == "t"
        assert info["records"] is None


class TestStubSpillBody:
    def test_stub_body_pieces(self, monkeypatch: pytest.MonkeyPatch) -> None:
        content = json.dumps([{"i": i} for i in range(40)])
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str=content,
                tool_name="search",
                tool_call_id="call_1",
                reason="large_output",
                status="error",
                existing_additional_kwargs={"pre": 1},
            ),
            fmt="json",
            sandbox_path=WROTE[1],
        )
        assert "Returned 40 items" in msg.content
        assert f"{len(content) / 1024:.1f} KB" in msg.content
        assert WROTE[1] in msg.content
        assert [line for line in str(msg.content).splitlines() if "Record fields:" in line] == [
            "[Record fields: i]"
        ]
        assert "[Mine only the matching slice into context with the tools below; " in msg.content
        assert "query_json" in msg.content
        assert (
            "mine it with `query_json` (filter/group_count_by/count_only) or `grep`"
            ". Only to ACT on many matches"
        ) in msg.content
        assert msg.status == "error"
        kw = msg.additional_kwargs
        assert kw["compaction_strategy"] == "workspace_spill"
        assert kw["original_length"] == len(content)
        assert kw["pre"] == 1

        info = read_offload(msg)
        assert info is not None and info["producer"] == "search"

    def test_stub_text_body_suggests_grep_only(self) -> None:
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str="log line\n" * 300,
                tool_name="run",
                tool_call_id="1",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            fmt="text",
            sandbox_path="/w/x.txt",
        )
        assert "grep" in msg.content
        assert "query_json" not in msg.content
        assert "mine it with `grep`. Only to ACT on many matches" in msg.content
        assert "Record fields:" not in msg.content
        assert "stored at: /w/x.txt]\n[Mine only" in msg.content

    def test_stub_jsonl_body_offers_query_json_bulk_mining(self) -> None:
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str=json.dumps([{"i": i} for i in range(40)]),
                tool_name="search",
                tool_call_id="call_1",
                reason="large_output",
                status="success",
                existing_additional_kwargs={},
            ),
            fmt="jsonl",
            sandbox_path=WROTE[1],
        )
        assert (
            "mine it with `query_json` (filter/group_count_by/count_only) or `grep`"
            ". Only to ACT on many matches"
        ) in msg.content

    def test_stub_fields_are_budgeted_in_first_seen_order(self) -> None:
        record = {"a" * 300: 1, "b" * 196: 1, "c" * 10: 1}
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str=json.dumps([record]),
                tool_name="search",
                tool_call_id="1",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            fmt="json",
            sandbox_path="/w/x.json",
        )
        (fields_line,) = [
            line for line in str(msg.content).splitlines() if "Record fields:" in line
        ]
        assert "a" * 300 in fields_line
        assert "b" * 196 in fields_line
        assert "c" * 10 not in fields_line

    def test_stub_fields_skip_duplicates_and_oversized_names(self) -> None:
        records = [
            {"from": "a@x.com", "subject": "one"},
            {"from": "b@x.com", "isRead": True, "x" * 600: 1, "threadId": "t1"},
        ]
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str=json.dumps(records),
                tool_name="search",
                tool_call_id="1",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            fmt="json",
            sandbox_path="/w/x.json",
        )
        (fields_line,) = [
            line for line in str(msg.content).splitlines() if "Record fields:" in line
        ]
        assert fields_line == "[Record fields: from, subject, isRead, threadId]"

    @pytest.mark.parametrize("fmt", ["json", "text"])
    def test_stub_leads_with_the_one_script_path(self, fmt: OffloadFmt) -> None:
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str=json.dumps([{"i": i} for i in range(40)]),
                tool_name="search",
                tool_call_id="1",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            fmt=fmt,
            sandbox_path="/w/x.json",
        )
        assert "ONE `bash` script" in msg.text
        assert "/w/x.json" in str(msg.content).split("ONE `bash` script")[1]
        assert "gaia.execute" in msg.text
        assert msg.content.index("ONE `bash` script") < msg.content.index("single lookup")


class TestLLMSummarizeInternals:
    async def test_prompt_carries_tool_name_and_sample(self) -> None:
        from langchain_core.messages import HumanMessage, SystemMessage

        _DIGEST_CAPTURE["messages"] = None
        result = await cm._llm_summarize_output(
            _RecordingDigestModel(), "HEAD" + "x" * 100_000 + "TAIL", "my_tool"
        )

        assert result == "ok"  # stripped
        system, human = present(_DIGEST_CAPTURE)["messages"]
        assert isinstance(system, SystemMessage) and "4000" in system.content
        assert isinstance(human, HumanMessage)
        assert "Tool: my_tool" in human.content
        assert "HEAD" in human.content and "TAIL" in human.content

    async def _digest_of(self, reply: object) -> tuple[str | None, _StubLog]:
        log = _StubLog()
        with (
            patch.object(cm, "ainvoke_llm", AsyncMock(return_value=reply)),
            patch.object(cm, "log", log),
        ):
            return await cm._llm_summarize_output(create_fake_llm([]), "content", "my_tool"), log

    async def test_unusable_payload_logs_and_falls_back(self) -> None:
        out, log = await self._digest_of(SimpleNamespace(content=12345, junk="x"))

        assert out is None
        matches = [(m, k) for m, k in log.records if "returned an unusable payload" in m]
        assert len(matches) == 1, log.records

    async def test_missing_content_attr_uses_empty_default(self) -> None:
        """A message without .content yields an empty digest -> 'was empty' warning, not a crash."""
        out, log = await self._digest_of(SimpleNamespace(no_content_attr=True))

        assert out is None
        matches = [(m, k) for m, k in log.records if "was empty" in m]
        assert len(matches) == 1
        # getattr defaults ('' vs None vs "XXXX") change which branch runs;
        # only the '' default reaches the was-empty warning
        assert matches[0][1] == {"tool_name": "my_tool"}

    async def test_over_cap_response_gets_truncation_suffix(self) -> None:
        out = await cm._llm_summarize_output(_OverCapDigestModel(), "content", "tool")
        assert out is not None
        assert out.endswith("…[digest truncated]")
        assert len(out) <= COMPACTION_SUMMARY_MAX_CHARS + len("…[digest truncated]")

    async def test_digest_at_exactly_the_cap_is_not_truncated(self) -> None:
        from langchain_core.messages import AIMessage

        class Exactly(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "exactly"

            def _generate(self, *a, **k):
                raise NotImplementedError

            async def _agenerate(self, messages, stop=None, run_manager=None, **k):
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(content="x" * COMPACTION_SUMMARY_MAX_CHARS)
                        )
                    ]
                )

        out = await cm._llm_summarize_output(Exactly(), "content", "tool")
        assert out is not None
        # >= instead of > here would append the truncation suffix at the cap
        assert not out.endswith("[digest truncated]")

    async def test_cap_slice_rstrips_trailing_whitespace(self) -> None:
        from langchain_core.messages import AIMessage

        from app.constants.summarization import (
            COMPACTION_SUMMARY_MAX_CHARS as MAX,
        )

        class Spaced(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "spaced"

            def _generate(self, *a, **k):
                raise NotImplementedError

            async def _agenerate(self, messages, stop=None, run_manager=None, **k):
                # the cap lands exactly on the two spaces, so rstrip() vs
                # lstrip() produces visibly different tails
                content = "a" * (MAX - 2) + "  " + "b" * 5
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content=content))])

        out = await cm._llm_summarize_output(Spaced(), "content", "tool")
        assert out is not None
        # lstrip() instead of rstrip() would leave leading whitespace of the
        # slice and cut the 'a's instead
        head, _, _ = out.partition("…[digest truncated]")
        assert head.endswith("aaaa")  # rstrip removed the spaces after the a's
        assert not head.endswith(" ")

    async def test_the_digest_is_one_bounded_call_booked_to_the_run_s_user(self) -> None:
        """Regression: the digest called the model directly, so no ledger row ever named its cost."""
        with (
            patch.object(cm, "ainvoke_llm", AsyncMock(return_value=AIMessage("fast"))) as call,
            set_config_context(
                {"configurable": {"user_id": "u1"}, "metadata": {"source_channel": "web"}}
            ) as context,
        ):
            await context.run(
                asyncio.create_task, cm._llm_summarize_output(_InstantDigestModel(), "small", "t")
            )

        sent = last_await(call).kwargs
        assert sent["label"] == "tool_digest"
        assert sent["config"]["configurable"]["user_id"] == "u1"
        assert sent["config"]["metadata"]["silent"] is True
        assert sent["config"]["metadata"]["source_channel"] == "web"
        assert sent["options"].timeout == COMPACTION_SUMMARY_TIMEOUT_SECONDS
        assert sent["options"].max_attempts == 1


class TestDigestWarningPayloads:
    """The fallback warnings carry the tool name and error type.

    Operators grep for them when a lane degrades; they must not be able to go None.
    """

    async def test_llm_failure_warning_names_tool_and_error(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            out = await cm._llm_summarize_output(_BrokenModel(), "content", "my_tool")
        finally:
            monkeypatch.undo()

        assert out is None
        matches = [(m, k) for m, k in log.records if "LLM compaction summary failed" in m]
        assert len(matches) == 1
        _, kwargs = matches[0]
        # exact payload: nothing dropped, nothing degraded to None
        assert kwargs == {
            "tool_name": "my_tool",
            "error": "endpoint down",
            "error_type": "RuntimeError",
        }

    async def test_empty_digest_warning_names_tool(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            out = await cm._llm_summarize_output(create_fake_llm(["   "]), "content", "my_tool")
        finally:
            monkeypatch.undo()

        assert out is None
        matches = [(m, k) for m, k in log.records if "LLM compaction summary was empty" in m]
        assert len(matches) == 1
        assert matches[0][1] == {"tool_name": "my_tool"}


class TestKwargPlumbing:
    """compact_tool_output forwards identity/reason/tool kwargs into the spill write, log payloads, and message fields.

    A None slipped into any of those is invisible in happy-path assertions,
    so capture everything at every boundary and compare exactly.
    """

    async def test_spill_write_receives_identity_and_raw_content(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=None)
        content = json.dumps([{"i": i} for i in range(500)])
        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={"user_id": "u-identity", "vfs_session_id": "c-identity"},
            state={"messages": []},
        )

        captured: dict = {}

        async def fake_write(**kwargs):
            captured.update(kwargs)
            return ("/host/path", "/workspace/sessions/c-identity/x.json")

        async def handler(_req):
            return ToolMessage(content=content, tool_call_id="call_1", name="search")

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=fake_write,
        ):
            await mw.awrap_tool_call(request, handler)

        assert captured["user_id"] == "u-identity"
        assert captured["conversation_id"] == "c-identity"
        # RAW content, not a preview or wrapper
        assert captured["content"] == content
        assert captured["relative_path"].startswith("tool_outputs/search_")

    async def test_digest_failure_warning_carries_tool_kwarg(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_BrokenModel())

            async def handler(_req):
                return ToolMessage(content="x" * 5000, tool_call_id="call_1", name="search")

            await mw.awrap_tool_call(_request(), handler)
        finally:
            monkeypatch.undo()

        fails = [(m, k) for m, k in log.records if "LLM compaction summary failed" in m]
        assert fails, log.records
        assert fails[0][1]["tool_name"] == "search"

    async def test_no_spill_warning_carries_tool_kwarg(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_BrokenModel())

            async def handler(_req):
                return ToolMessage(content="x" * 5000, tool_call_id="call_1", name="search")

            await mw.awrap_tool_call(_request(), handler)
        finally:
            monkeypatch.undo()

        stops = [m for m, _ in log.records if "No spill and no LLM digest" in m]
        assert stops, log.records


class TestCompactToolOutputBoundary:
    """Every kwarg compact_tool_output forwards must land somewhere observable.

    Message fields, log payloads, write kwargs — or a None can slip through.
    """

    async def test_digest_success_path_pins_every_forwarded_kwarg(self) -> None:
        from langchain_core.messages import AIMessage

        captured: dict = {}

        class Capturing(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "capturing"

            def _generate(self, *a, **k):
                raise NotImplementedError

            async def _agenerate(self, messages, stop=None, run_manager=None, **k):
                captured["messages"] = messages
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content="the digest"))]
                )

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=Capturing())
        content = json.dumps([{"i": i} for i in range(500)])
        original = ToolMessage(
            content=content,
            tool_call_id="call_1",
            name="search",
            additional_kwargs={"custom": "keep"},
        )
        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "conv1"},
            state={"messages": []},
        )

        async def handler(_req):
            return original

        wrote: dict = {}

        async def fake_write(**kwargs):
            wrote.update(kwargs)
            return ("/host", "/workspace/sessions/conv1/tool_outputs/x.json")

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=fake_write,
        ):
            result = await mw.awrap_tool_call(request, handler)

        from langgraph.types import Command

        assert isinstance(result, Command)
        msg = result.update["messages"][0]
        # tool_name reached both the message name and the summarizer prompt
        assert msg.name == "search"
        assert msg.content.startswith("[search compacted: large_output")
        human = captured["messages"][1]
        assert "Tool: search" in human.content
        # reason reached the header; size reached the pointer (1024-based)
        kb = f"{len(content) / 1024:.1f} KB"
        assert kb in msg.content
        # caller's kwargs survive the merge
        assert msg.additional_kwargs["custom"] == "keep"

    async def test_juicefs_warning_payload_is_exact(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_BrokenModel())

            async def handler(_req):
                return ToolMessage(content="x" * 5000, tool_call_id="c1", name="search")

            await mw.awrap_tool_call(_request(), handler)
        finally:
            monkeypatch.undo()

        juice = [(m, k) for m, k in log.records if "Workspace unavailable" in m]
        assert len(juice) == 1
        msg, kwargs = juice[0]
        assert kwargs == {"tool_name": "search", "error_type": "JuiceFSUnavailable"}

    async def test_spill_error_warning_payload_is_exact(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_BrokenModel())

            async def handler(_req):
                return ToolMessage(content="x" * 5000, tool_call_id="c1", name="search")

            with patch(
                "app.agents.middleware.compaction.write_session_file",
                new_callable=AsyncMock,
                side_effect=OSError("disk exploded"),
            ):
                await mw.awrap_tool_call(_request(), handler)
        finally:
            monkeypatch.undo()

        errs = [(m, k) for m, k in log.records if "Workspace spill failed" in m]
        assert len(errs) == 1
        _, kwargs = errs[0]
        assert kwargs["tool_name"] == "search"
        assert kwargs["error_type"] == "OSError"

    async def test_truncation_path_pins_message_fields_and_kwargs(self) -> None:
        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=None)

            async def handler(_req):
                return ToolMessage(
                    content="x" * 5000,
                    tool_call_id="call_9",
                    name="run_query",
                    additional_kwargs={"keepme": True},
                )

            await mw.awrap_tool_call(_request(), handler)
        finally:
            monkeypatch.undo()

        stops = [(m, k) for m, k in log.records if "No spill and no LLM digest" in m]
        assert len(stops) == 1
        _, kwargs = stops[0]
        # exact payload: tool_name present (not None), nothing extra
        assert kwargs == {"tool_name": "search"}


class TestTruncateTierKwargs:
    """The truncation fallback receives the caller's context intact."""

    async def test_truncate_tier_receives_full_context(self) -> None:
        seen: dict = {}

        def fake_truncate(output):
            kwargs = vars(output)
            seen.update(kwargs)
            return ToolMessage(
                content="[Compacted in context]",
                tool_call_id="call_9",
                name=kwargs.get("tool_name", ""),
            )

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_BrokenModel())
        content = json.dumps([{"i": i} for i in range(500)])
        request = tool_call_request(
            {"name": "run_query", "id": "call_9", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "conv1"},
            state={"messages": []},
        )

        async def handler(_req):
            return ToolMessage(
                content=content,
                tool_call_id="call_9",
                name="run_query",
                additional_kwargs={"keepme": True},
            )

        async def no_digest(llm, content_str, tool_name):
            return None

        with (
            patch.object(cm, "_write_raw_output", side_effect=RuntimeError("no storage")),
            patch.object(cm, "_llm_summarize_output", side_effect=no_digest),
            patch.object(cm, "_truncate_in_context", side_effect=fake_truncate),
        ):
            result = await mw.awrap_tool_call(request, handler)
            print("\nRESULT:", type(result).__name__, getattr(result, "additional_kwargs", {}))

        assert seen.get("tool_name") == "run_query", seen
        assert seen["reason"].startswith("large_output")
        assert seen["status"] == "success"
        assert seen["existing_additional_kwargs"] == {"keepme": True}
        assert seen["content_str"] == content


class TestNoSpillWarningPayload:
    async def test_truncation_warning_kwargs_are_exact(self) -> None:
        from app.agents.middleware import compaction as cm

        log = _StubLog()

        async def no_digest(llm, content_str, tool_name):
            return None

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)

        def raise_no_storage(*a, **k):
            raise RuntimeError("no storage")

        monkeypatch.setattr(cm, "_write_raw_output", raise_no_storage)
        monkeypatch.setattr(cm, "_llm_summarize_output", no_digest)
        try:
            await cm.compact_tool_output(
                context_usage=0.5,
                output=ToolOutput(content="x" * 5000, tool_name="run_query", tool_call_id="c9"),
                workspace=Workspace(user_id="u1", conversation_id="conv1"),
                policy=CompactionPolicy(max_output_chars=1000, compaction_threshold=0.4),
            )
        finally:
            monkeypatch.undo()

        matches = [(m, k) for m, k in log.records if "No spill and no LLM digest" in m]
        assert len(matches) == 1
        assert matches[0][1] == {"tool_name": "run_query"}


class TestStubSpillKwargsExact:
    def test_additional_kwargs_dict_is_exact(self) -> None:
        from app.agents.middleware.compaction import _stub_spill_message

        content = json.dumps([{"i": 1}])
        msg = _stub_spill_message(
            _CompactionTarget(
                content_str=content,
                tool_name="search",
                tool_call_id="call_1",
                reason="large_output",
                status="success",
                existing_additional_kwargs={},
            ),
            fmt="json",
            sandbox_path=WROTE[1],
        )
        # exact dict: a renamed or dropped key cannot hide
        assert msg.additional_kwargs["compaction_reason"] == "large_output"
        assert msg.additional_kwargs["compaction_strategy"] == "workspace_spill"


class TestDigestKBFigure:
    def test_kb_figure_uses_1024(self) -> None:
        """1024 vs 1025 differs at this length: 100000/1024=97.7, /1025=97.6."""
        from app.agents.middleware.compaction import _summarized_compact_message

        msg = _summarized_compact_message(
            _CompactionTarget(
                content_str="z" * 100_000,
                tool_name="t",
                tool_call_id="c",
                reason="r",
                status="success",
                existing_additional_kwargs={},
            ),
            summary="s",
            spilled=("json", "/w/x.json"),
        )
        assert "97.7 KB" in msg.content


class TestSignatureDefaultsAndBranches:
    """Signature defaults and branch polarity on compact_tool_output itself."""

    def test_default_always_persist_is_false(self) -> None:
        """Without always_persist, a small output must stay inline."""
        result = asyncio.run(
            cm.compact_tool_output(
                context_usage=0.0,
                output=ToolOutput(content="small", tool_name="search", tool_call_id="c1"),
                workspace=Workspace(user_id="u1", conversation_id="c1"),
                policy=CompactionPolicy(max_output_chars=100_000, compaction_threshold=0.4),
            )
        )
        assert result is None

    def test_small_output_stays_inline_without_always_persist(self) -> None:
        """The default always_persist=False must leave small outputs inline."""
        result = asyncio.run(
            cm.compact_tool_output(
                context_usage=0.0,
                output=ToolOutput(content="small output", tool_name="search", tool_call_id="c1"),
                workspace=Workspace(user_id="u1", conversation_id="c1"),
                policy=CompactionPolicy(max_output_chars=100_000, compaction_threshold=0.4),
            )
        )
        assert result is None


class TestNoWorkspaceIdentityWarningPayload:
    async def test_warning_kwargs_are_exact(self) -> None:
        log = _StubLog()

        async def fake_digest(llm, content_str, tool_name):
            return "digest"

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            await cm.compact_tool_output(
                context_usage=0.5,
                summary_llm=_RecordingDigestModel(),
                output=ToolOutput(content="x" * 5000, tool_name="search", tool_call_id="c1"),
                workspace=Workspace(user_id=None, conversation_id=None),
                policy=CompactionPolicy(max_output_chars=100_000, compaction_threshold=0.4),
            )
        finally:
            monkeypatch.undo()

        matches = [(m, k) for m, k in log.records if "no workspace identity" in m]
        assert len(matches) == 1
        _, kwargs = matches[0]
        # exact payload: nothing dropped or set to None
        assert kwargs == {"tool_name": "search", "user_id": "missing", "conversation_id": "missing"}

    async def test_partial_identity_shows_set(self) -> None:
        log = _StubLog()

        async def fake_digest(llm, content_str, tool_name):
            return "d"

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            await cm.compact_tool_output(
                context_usage=0.5,
                summary_llm=_RecordingDigestModel(),
                output=ToolOutput(content="x" * 5000, tool_name="search", tool_call_id="c1"),
                workspace=Workspace(user_id="u1", conversation_id=None),
                policy=CompactionPolicy(max_output_chars=100_000, compaction_threshold=0.4),
            )
        finally:
            monkeypatch.undo()

        matches = [(m, k) for m, k in log.records if "no workspace identity" in m]
        assert len(matches) == 1
        assert matches[0][1] == {
            "tool_name": "search",
            "user_id": "set",
            "conversation_id": "missing",
        }


class TestFullKwargsCapture:
    """Patch every internal function, drive all three tiers, and assert the EXACT kwargs each receives.

    Any dropped or None'd kwarg fails.
    """

    async def test_digest_path_kwargs(self) -> None:
        import json as _json

        calls = {}

        async def fake_write(**kw):
            return ("/host", "/workspace/sessions/c/tool_outputs/x.json")

        async def fake_digest(llm, content_str, tool_name):
            calls["digest"] = {"content_str": content_str, "tool_name": tool_name}
            return "the digest"

        captured_msg = {}

        def fake_summarized(output, **rest):
            kw = {**vars(output), **rest}
            calls["summarized"] = dict(kw)
            msg = ToolMessage(
                content=f"[{kw['tool_name']}] {kw['summary']}",
                tool_call_id=kw["tool_call_id"],
                name=kw["tool_name"],
                status=kw["status"],
            )
            captured_msg["msg"] = msg
            return msg

        class _Digest(BaseChatModel):
            @property
            def _llm_type(self):
                return "digest"

            def _generate(self, *a, **k):
                raise NotImplementedError

            async def _agenerate(self, messages, stop=None, run_manager=None, **k):
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content="the digest"))]
                )

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_Digest())
        content = _json.dumps([{"i": i} for i in range(300)])

        async def handler(_req):
            return ToolMessage(content=content, tool_call_id="call_1", name="search")

        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "c1"},
            state={"messages": []},
        )

        with (
            patch.object(cm, "_write_raw_output", side_effect=fake_write),
            patch.object(cm, "_summarized_compact_message", side_effect=fake_summarized),
        ):
            await mw.awrap_tool_call(request, handler)

        s = calls["summarized"]
        assert s["summary"] == "the digest"
        assert s["tool_name"] == "search"
        assert s["tool_call_id"] == "call_1"
        assert s["reason"].startswith("large_output")
        assert s["status"] == "success"
        assert s["content_str"] == content
        assert s["spilled"] is not None
        assert s["existing_additional_kwargs"] == {}

    async def test_truncate_path_kwargs(self) -> None:
        import json as _json

        from app.agents.middleware import compaction as cm

        calls = {}

        async def fake_write(**kw):
            raise RuntimeError("no storage")

        async def fake_no_digest(llm, content_str, tool_name):
            return None

        def fake_truncate(output):
            kw = vars(output)
            calls.update(kw)
            return ToolMessage(
                content="[Compacted in context]",
                tool_call_id=kw["tool_call_id"],
                name=kw["tool_name"],
                status=kw["status"],
            )

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        content = _json.dumps([{"i": i} for i in range(300)])

        async def handler(_req):
            return ToolMessage(content=content, tool_call_id="call_1", name="search")

        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "c1"},
            state={"messages": []},
        )

        with (
            patch.object(cm, "_write_raw_output", side_effect=fake_write),
            patch.object(cm, "_llm_summarize_output", side_effect=fake_no_digest),
            patch.object(cm, "_truncate_in_context", side_effect=fake_truncate),
        ):
            _ = await mw.awrap_tool_call(request, handler)

        assert calls["content_str"] == content
        assert calls["tool_name"] == "search"
        assert calls["tool_call_id"] == "call_1"
        assert calls["reason"].startswith("large_output")
        assert calls["status"] == "success"
        assert calls["existing_additional_kwargs"] == {}

    async def test_stub_spill_path_kwargs(self) -> None:
        import json as _json

        from app.agents.middleware import compaction as cm

        calls = {}

        async def fake_write(**kw):
            return ("json", "/workspace/sessions/c/x.json")

        def fake_stub(output, **rest):
            kw = {**vars(output), **rest}
            calls.update(kw)
            return ToolMessage(
                content=f"[{kw['tool_name']}] {kw['sandbox_path']}",
                tool_call_id=kw["tool_call_id"],
                name=kw["tool_name"],
                status=kw["status"],
            )

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        content = _json.dumps([{"i": i} for i in range(300)])

        async def handler(_req):
            return ToolMessage(content=content, tool_call_id="call_1", name="search")

        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "c1"},
            state={"messages": []},
        )

        with (
            patch.object(cm, "_write_raw_output", side_effect=fake_write),
            patch.object(cm, "_stub_spill_message", side_effect=fake_stub),
        ):
            await mw.awrap_tool_call(request, handler)

        assert calls["fmt"] == "json"
        assert calls["sandbox_path"] == "/workspace/sessions/c/x.json"
        assert calls["content_str"] == content
        assert calls["tool_name"] == "search"
        assert calls["tool_call_id"] == "call_1"
        assert calls["reason"].startswith("large_output")
        assert calls["status"] == "success"
        assert calls["existing_additional_kwargs"] == {}


class TestUnusablePayloadKwargs:
    """The narrowing branch must reject non-str/list content."""

    async def test_unusable_payload_kwargs_are_exact(self) -> None:
        from app.agents.middleware import compaction as cm

        async def _int_content(_messages: LanguageModelInput) -> BaseMessage:
            # model_construct skips validation so the reply can carry non-text content
            return AIMessage.model_construct(content=12345)

        log = _StubLog()
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            out = await cm._llm_summarize_output(RunnableLambda(_int_content), "content", "my_tool")
        finally:
            monkeypatch.undo()

        assert out is None
        matches = [(m, k) for m, k in log.records if "unusable payload" in m]
        assert len(matches) == 1
        # every kwarg present, nothing None'd or dropped
        assert matches[0][1] == {"tool_name": "my_tool", "payload_type": "int"}

    async def test_no_workspace_warning_missing_strings_exact(self) -> None:
        """The 'set'/'missing' strings in the identity-warning kwargs are load-bearing — operators grep for them."""
        from app.agents.middleware import compaction as cm

        log = _StubLog()

        async def fake_digest(llm, content_str, tool_name):
            return "d"

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            await cm.compact_tool_output(
                context_usage=0.5,
                summary_llm=None,
                output=ToolOutput(content="x" * 5000, tool_name="search", tool_call_id="c1"),
                workspace=Workspace(user_id=None, conversation_id=None),
                policy=CompactionPolicy(max_output_chars=100_000, compaction_threshold=0.4),
            )
        finally:
            monkeypatch.undo()

        matches = [(m, k) for m, k in log.records if "no workspace identity" in m]
        assert len(matches) == 1
        _, kwargs = matches[0]
        assert "XXmissingXX" not in kwargs.values()
        assert "MISSING" not in kwargs.values()
        assert kwargs["user_id"] == "missing"
        assert kwargs["conversation_id"] == "missing"


class TestWritePathAndIdentityKwargs:
    """Kills the remaining write-path and identity-warning mutants."""

    def test_write_raw_output_timestamp_format_is_exact(self) -> None:
        import asyncio
        import re as _re

        from app.agents.middleware.compaction import _write_raw_output as wro_fn

        captured = {}

        async def fake_write(*, user_id, conversation_id, relative_path, content):
            captured["relative_path"] = relative_path
            return ("/h", "/w/s/c/" + relative_path)

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "write_session_file", fake_write)
        try:
            asyncio.run(
                wro_fn(content_str='{"a": 1}', tool_name="search", user_id="u", conversation_id="c")
            )
        finally:
            monkeypatch.undo()

        m = _re.search(
            r"search_\d{8}_\d{6}_[0-9a-f]{8}\.(json|jsonl|txt)$", captured["relative_path"]
        )
        assert m is not None, captured["relative_path"]

    async def test_no_identity_warning_conversation_id_set_variant(self) -> None:
        from app.agents.middleware import compaction as cm

        log = _StubLog()

        async def fake_digest(llm, content_str, tool_name):
            return "d"

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            await cm.compact_tool_output(
                context_usage=0.5,
                summary_llm=None,
                output=ToolOutput(content="x" * 5000, tool_name="search", tool_call_id="c1"),
                workspace=Workspace(user_id="u1", conversation_id=None),
                policy=CompactionPolicy(max_output_chars=100_000, compaction_threshold=0.4),
            )
        finally:
            monkeypatch.undo()

        matches = [(m, k) for m, k in log.records if "no workspace identity" in m]
        assert len(matches) == 1
        _, kwargs = matches[0]
        assert kwargs["user_id"] == "set"
        assert kwargs["conversation_id"] == "missing"

    async def test_spill_error_payload_includes_message_and_type(self) -> None:
        from app.agents.middleware import compaction as cm

        log = _StubLog()

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(cm, "log", log)
        try:
            mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=_BrokenModel())

            async def handler(_req):
                return ToolMessage(content="x" * 5000, tool_call_id="c1", name="search")

            with patch(
                "app.agents.middleware.compaction.write_session_file",
                new_callable=AsyncMock,
                side_effect=OSError("disk exploded badly"),
            ):
                await mw.awrap_tool_call(_request(), handler)
        finally:
            monkeypatch.undo()

        errs = [(m, k) for m, k in log.records if "Workspace spill failed" in m]
        assert len(errs) == 1
        _, kwargs = errs[0]
        # exact payload: every field present with real values
        assert kwargs["tool_name"] == "search"
        assert kwargs["error"] == "disk exploded badly"
        assert kwargs["error_type"] == "OSError"

    async def test_stub_spill_kwargs_merge_preserves_existing(self) -> None:
        import json as _json

        from app.agents.middleware import compaction as cm

        calls = {}

        async def fake_write(**kw):
            return ("json", "/workspace/sessions/c/x.json")

        def fake_stub(output, **rest):
            kw = {**vars(output), **rest}
            calls.update(kw)
            return ToolMessage(content="stub", tool_call_id="call_1", name="search")

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        content = _json.dumps([{"i": i} for i in range(300)])

        async def handler(_req):
            return ToolMessage(
                content=content,
                tool_call_id="call_1",
                name="search",
                additional_kwargs={"pre": True},
            )

        request = tool_call_request(
            {"name": "search", "id": "call_1", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "c1"},
            state={"messages": []},
        )

        with (
            patch.object(cm, "_write_raw_output", side_effect=fake_write),
            patch.object(cm, "_stub_spill_message", side_effect=fake_stub),
        ):
            await mw.awrap_tool_call(request, handler)

        assert calls["existing_additional_kwargs"] == {"pre": True}


class TestCommandReturningToolsAreCompacted:
    """spawn_subagent and activate_integration return a Command so they can bind tools or drive the graph — their ToolMessage rides inside it.

    Before this was unwrapped, awrap_tool_call returned early on anything that was not a bare
    ToolMessage, so those outputs were never compacted at any size.
    """

    @staticmethod
    async def _run(mw, payload: str, update_extra: dict | None = None):
        inner = _tool_msg(payload)
        update = {"messages": [inner], **(update_extra or {})}

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return Command(update=update)

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            return_value=WROTE,
        ):
            return await mw.awrap_tool_call(_request(), handler)

    async def test_a_command_wrapped_output_is_compacted(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        big = json.dumps([{"i": i} for i in range(500)])

        result = await self._run(mw, big)

        assert isinstance(result, Command)
        message = result.update["messages"][0]
        assert message.additional_kwargs["compacted"] is True
        assert len(message.content) < len(big)

    async def test_the_tool_s_own_bindings_survive_compaction(self) -> None:
        """The Command exists to bind tools."""
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        big = json.dumps([{"i": i} for i in range(500)])

        result = await self._run(mw, big, {"selected_tool_ids": ["GMAIL_FETCH_MESSAGES"]})

        bound = result.update["selected_tool_ids"]
        assert bound[0] == "GMAIL_FETCH_MESSAGES"
        assert "query_json" in bound and "grep" in bound

    async def test_a_small_command_output_is_left_alone(self) -> None:
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)

        result = await self._run(mw, "tiny", {"selected_tool_ids": ["read"]})

        assert result.update["messages"][0].content == "tiny"
        assert result.update["selected_tool_ids"] == ["read"]

    async def test_a_multi_message_command_passes_through(self) -> None:
        """Only a single-ToolMessage Command is a tool output; anything else is graph control flow and must not be rewritten."""
        mw = WorkspaceCompactionMiddleware(max_output_chars=1000)
        big = json.dumps([{"i": i} for i in range(500)])
        update = {"messages": [_tool_msg(big), _tool_msg(big)]}

        async def handler(  # NOSONAR python:S7503 awaited by awrap_tool_call; must be a coroutine
            _req,
        ):
            return Command(update=update)

        result = await mw.awrap_tool_call(_request(), handler)
        assert isinstance(result, Command)
        assert result.update["messages"][0].content == big


class _S(TypedDict):
    done: bool


class TestDigestNeverStreamsAsReply:
    """Regression: the digest call ran inside the tool node with no silent flag.

    LangGraph's messages stream carries every chat model run in a node, and the
    executor/subagent/workflow drivers fold any non-silent chunk into the result.
    """

    async def test_digest_tokens_stream_silent(self) -> None:
        async def tool_node(state: _S) -> _S:
            llm = GenericFakeChatModel(messages=iter([AIMessage(content="DIGEST TEXT")]))
            await cm._llm_summarize_output(llm, "x" * 10_000, "web")
            return {"done": True}

        builder = state_graph(_S, input_schema=_S, output_schema=_S)
        builder.add_node("tools", tool_node)
        builder.set_entry_point("tools")
        silent_flags = [
            bool(metadata.get("silent"))
            async for chunk, metadata in builder.compile().astream(
                {"done": False}, stream_mode="messages"
            )
            if isinstance(chunk, AIMessageChunk)
            and isinstance(metadata, dict)
            and chunk.text.strip()
        ]

        assert silent_flags and all(silent_flags)


def test_an_output_exactly_at_the_size_limit_stays_inline_and_at_the_context_threshold_spills() -> (
    None
):
    content = "a" * (MIN_COMPACTION_SIZE + 1)
    policy = CompactionPolicy(max_output_chars=len(content), compaction_threshold=0.5)

    assert should_compact_output(content, 0.0, policy) == (False, "")
    assert should_compact_output(content, 0.5, policy)[0] is True


def test_the_spill_stub_names_the_tool_and_sizes_the_file_in_kilobytes() -> None:
    content = json.dumps(list(range(30000))).ljust(204800)
    msg = _stub_spill_message(
        _CompactionTarget(
            content_str=content,
            tool_name="search",
            tool_call_id="call_1",
            reason="large_output",
            status="success",
            existing_additional_kwargs={},
        ),
        fmt="json",
        sandbox_path=WROTE[1],
    )

    assert "[search] Returned 30000 items" in msg.content
    assert f"Full output (200.0 KB / {len(content)} chars)" in msg.content


def test_an_in_context_truncation_records_why_it_compacted() -> None:
    kept = COMPACTION_FALLBACK_HEAD_CHARS + COMPACTION_FALLBACK_TAIL_CHARS
    msg = present(
        cm._truncate_in_context(
            _CompactionTarget(
                content_str="a" * (kept + 1),
                tool_name="search",
                tool_call_id="call_1",
                reason="large_output",
                status="success",
                existing_additional_kwargs={},
            )
        )
    )

    assert msg.additional_kwargs["compaction_reason"] == "large_output"


async def test_an_output_carrying_inline_media_is_never_compacted() -> None:
    content: list[str | dict[str, object]] = [
        {"type": "text", "text": "a" * 5000},
        {"type": "image", "base64": "aGk=", "mime_type": "image/png"},
    ]

    result = await cm.compact_tool_output(
        ToolOutput(content=content, tool_name="search", tool_call_id="call_1"),
        Workspace(user_id=None, conversation_id=None),
        CompactionPolicy(max_output_chars=1000, compaction_threshold=0.9),
        context_usage=0.0,
    )

    assert result is None


async def test_an_always_persist_tool_is_spilled_however_small_its_output() -> None:
    mw = WorkspaceCompactionMiddleware(tool_rules=ToolRules(always_persist=["search"]))

    async def handler(_req: ToolCallRequest) -> ToolMessage:
        return _tool_msg("tiny")

    with patch.object(cm, "write_session_file", new_callable=AsyncMock, return_value=WROTE):
        result = await mw.awrap_tool_call(_request(), handler)

    assert isinstance(result, Command)
    assert result.update["messages"][0].additional_kwargs["compacted"] is True


class TestInlinePreviewThreshold:
    """Spilled outputs <= llm_digest_min_chars skip the extra LLM digest call."""

    async def test_spilled_structured_records_under_threshold_skip_llm_digest(self) -> None:
        _DIGEST_CAPTURE.clear()
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=1_000,
            summary_llm=_RecordingDigestModel(),
            llm_digest_min_chars=60_000,
        )
        content = json.dumps([{"id": i, "subject": f"Mail {i} " + "x" * 80} for i in range(200)])
        assert 16_000 < len(content) <= 60_000

        async def handler(_req: ToolCallRequest) -> ToolMessage:
            return _tool_msg(content, name="GMAIL_FETCH_MESSAGES")

        with patch.object(cm, "write_session_file", new_callable=AsyncMock, return_value=WROTE):
            result = await mw.awrap_tool_call(_request(), handler)

        assert _DIGEST_CAPTURE == {}
        msg = result.update["messages"][0] if isinstance(result, Command) else result
        assert msg.additional_kwargs["compaction_strategy"] == "inline_preview_workspace_spill"
        assert "Showing " in msg.content and " of 200 records:" in msg.content
        assert WROTE[1] in msg.content
        assert len(msg.content) < len(content)
        if isinstance(result, Command):
            assert "query_json" in result.update["selected_tool_ids"]

    async def test_spilled_plain_text_under_threshold_keeps_head_and_tail_without_llm(self) -> None:
        _DIGEST_CAPTURE.clear()
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=1_000,
            summary_llm=_RecordingDigestModel(),
            llm_digest_min_chars=60_000,
        )
        content = "HEAD_MARK_" + ("a" * 25_000) + "_TAIL_MARK"

        async def handler(_req: ToolCallRequest) -> ToolMessage:
            return _tool_msg(content, name="search")

        with patch.object(cm, "write_session_file", new_callable=AsyncMock, return_value=WROTE):
            result = await mw.awrap_tool_call(_request(), handler)

        assert _DIGEST_CAPTURE == {}
        msg = result.update["messages"][0] if isinstance(result, Command) else result
        assert msg.additional_kwargs["compaction_strategy"] == "inline_preview_workspace_spill"
        assert "HEAD_MARK_" in msg.content
        assert "_TAIL_MARK" in msg.content
        assert "chars omitted; mine full file below" in msg.content

    async def test_spilled_output_over_threshold_uses_llm_digest(self) -> None:
        _DIGEST_CAPTURE.clear()
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=1_000,
            summary_llm=_RecordingDigestModel(),
            llm_digest_min_chars=60_000,
        )
        content = "x" * 65_000

        async def handler(_req: ToolCallRequest) -> ToolMessage:
            return _tool_msg(content, name="search")

        with patch.object(cm, "write_session_file", new_callable=AsyncMock, return_value=WROTE):
            result = await mw.awrap_tool_call(_request(), handler)

        assert "messages" in _DIGEST_CAPTURE
        msg = result.update["messages"][0] if isinstance(result, Command) else result
        assert msg.additional_kwargs["compaction_strategy"] == "llm_summary_workspace_spill"

    async def test_unspilled_output_under_threshold_skips_llm_digest(self) -> None:
        _DIGEST_CAPTURE.clear()
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=1_000,
            summary_llm=_RecordingDigestModel(),
            llm_digest_min_chars=60_000,
        )
        content = "UNSPILLED_HEAD_" + ("x" * 20_000) + "_UNSPILLED_TAIL"

        async def handler(_req: ToolCallRequest) -> ToolMessage:
            return _tool_msg(content, name="search")

        with patch.object(
            cm, "write_session_file", new_callable=AsyncMock, side_effect=JuiceFSUnavailable("down")
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert _DIGEST_CAPTURE == {}
        assert isinstance(result, ToolMessage)
        assert result.additional_kwargs["compaction_strategy"] == "inline_preview_truncated"
        assert "UNSPILLED_HEAD_" in result.content
        assert "_UNSPILLED_TAIL" in result.content
        assert "middle chars omitted]" in result.content

    async def test_unspilled_output_over_threshold_uses_llm_digest(self) -> None:
        _DIGEST_CAPTURE.clear()
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=1_000,
            summary_llm=_RecordingDigestModel(),
            llm_digest_min_chars=60_000,
        )
        content = "x" * 65_000

        async def handler(_req: ToolCallRequest) -> ToolMessage:
            return _tool_msg(content, name="search")

        with patch.object(
            cm, "write_session_file", new_callable=AsyncMock, side_effect=JuiceFSUnavailable("down")
        ):
            result = await mw.awrap_tool_call(_request(), handler)

        assert "messages" in _DIGEST_CAPTURE
        assert isinstance(result, ToolMessage)
        assert result.additional_kwargs["compaction_strategy"] == "llm_summary"


def test_comms_middleware_bounds_tool_outputs_tighter_than_executor() -> None:
    from app.agents.middleware.factory import (
        create_comms_middleware,
        create_executor_middleware,
    )
    from app.constants.summarization import COMPACTION_MAX_OUTPUT_CHARS

    llm = create_fake_llm(["ok"])
    comms_mw = next(
        mw
        for mw in create_comms_middleware(frozenset(), llm)
        if isinstance(mw, WorkspaceCompactionMiddleware)
    )
    exec_mw = next(
        mw
        for mw in create_executor_middleware(chat_llm=llm)
        if isinstance(mw, WorkspaceCompactionMiddleware)
    )

    assert comms_mw.max_output_chars == 12_000
    assert exec_mw.max_output_chars == COMPACTION_MAX_OUTPUT_CHARS == 32_000
