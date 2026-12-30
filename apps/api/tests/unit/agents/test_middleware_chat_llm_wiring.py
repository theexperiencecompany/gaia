"""The middleware stack rides the graph's chat LLM — no separate model lane.

Summarization and the compaction digest receive the same chat_llm instance
the conversation runs on; per-request routing happens via the ambient
configurable, exactly like the model node's llm.with_config(...). These
tests pin that wiring so a separate resolution path can't creep back in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models import BaseChatModel, LanguageModelInput, LanguageModelLike
from langchain_core.messages import AIMessage, ToolCall, ToolMessage
from langchain_core.runnables import Runnable, RunnableBinding, RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from app.agents.middleware.accounting import LLMAccountingMiddleware
from app.agents.middleware.browser_session_tools import BrowserSessionToolsMiddleware
from app.agents.middleware.browser_stop import BrowserStopMiddleware
from app.agents.middleware.compaction import WorkspaceCompactionMiddleware
from app.agents.middleware.empty_completion import EmptyCompletionRetryMiddleware
from app.agents.middleware.factory import (
    RECORD_LIMITED_TOOLS,
    SPAWN_SUBAGENT_TOOL,
    TOOL_DISCOVERY_TOOL_NAMES,
    AccountingOptions,
    ContextOptions,
    LoopGuardOptions,
    SubagentStackOptions,
    create_comms_history_fold,
    create_comms_middleware,
    create_executor_middleware,
    create_middleware_stack,
    create_subagent_middleware,
)
from app.agents.middleware.hil_approval import HILApprovalMiddleware
from app.agents.middleware.interrupted_lookups import InterruptedLookupsMiddleware
from app.agents.middleware.loop_guard import LoopGuardMiddleware
from app.agents.middleware.media import MediaDescriptionMiddleware
from app.agents.middleware.opening_activations import OpeningActivationsMiddleware
from app.agents.middleware.subagent import SubagentMiddleware
from app.agents.middleware.summarization import (
    WorkspaceArchivingSummarizationMiddleware,
)
from app.agents.middleware.tool_dedupe import ToolDedupeMiddleware
from app.agents.tools.core.tool_runtime_config import ToolRuntimeConfig
from app.constants.llm import CODING_TOOL_NAMES, EXECUTOR_SEGMENT_STEPS
from app.constants.summarization import (
    COMMS_SUMMARIZATION_CEILING_TOKENS,
    COMMS_SUMMARIZATION_KEEP_TOKENS,
    COMMS_SUMMARIZATION_TRIGGER_TOKENS,
    WORKER_FOLD_KEEP_TOKENS,
    WORKER_FOLD_TRIGGER_TOKENS,
    WORKER_SUMMARY_APPEND_MAX_TOKENS,
)
from app.services.storage import JuiceFSUnavailable
from tests.helpers import BindableToolsFakeModel, present, tool_call_request

COMPACTION_EXCLUSIONS = SPAWN_SUBAGENT_TOOL | CODING_TOOL_NAMES | TOOL_DISCOVERY_TOOL_NAMES


def _fake_llm() -> BaseChatModel:
    llm = BindableToolsFakeModel(responses=[])
    # Fractional-window middleware reads this at construction, exactly as it
    # does for the real chat LLM (init_*_llm pin it there).
    llm.profile = {"max_input_tokens": 100_000}
    return llm


def _summary_llm(summarizer: WorkspaceArchivingSummarizationMiddleware) -> Runnable[Any, Any]:
    """Return the chat LLM under the summarizer's silent binding."""
    binding = cast(RunnableBinding[Any, Any], summarizer.model)
    assert binding.config.get("metadata", {}).get("silent") is True
    return binding.bound


@tool
def _spawnable_tool(query: str) -> str:
    """Stand in for a real tool handed to spawned subagents."""
    return query


def _types(stack: Sequence[object]) -> list[type]:
    return [type(mw) for mw in stack]


class TestChatLlmWiring:
    def test_summarization_and_compaction_share_the_chat_llm(self) -> None:
        llm = _fake_llm()
        stack = create_middleware_stack(chat_llm=llm)

        summarizer = next(
            mw for mw in stack if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)
        )
        compactor = next(mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware))
        assert _summary_llm(summarizer) is llm
        assert compactor.summary_llm is llm

    def test_a_worker_stack_folds_at_the_worker_context_budget(self) -> None:
        stack = create_middleware_stack(chat_llm=_fake_llm())

        summarizer = next(
            mw for mw in stack if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)
        )
        assert summarizer.trigger == ("tokens", WORKER_FOLD_TRIGGER_TOKENS)
        assert summarizer.keep == ("tokens", WORKER_FOLD_KEEP_TOKENS)

    def test_executor_stack_takes_chat_llm(self) -> None:
        llm = _fake_llm()
        stack = create_executor_middleware(chat_llm=llm)
        compactor = next(mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware))
        assert compactor.summary_llm is llm

    def test_comms_gets_summarization_on_the_chat_llm_and_compaction(self) -> None:
        llm = _fake_llm()
        stack = create_comms_middleware(lookup_tools=frozenset(), chat_llm=llm)

        summarizer = next(
            mw for mw in stack if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)
        )
        assert _summary_llm(summarizer) is llm
        compactor = next(mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware))
        assert compactor.summary_llm is llm
        # Unified comms runs everyday tools directly and reads archived details via read_tool.
        assert summarizer.archive == "read_tool"
        # Settled turns fold in the background at the budget; the in-graph fold is the
        # safety valve past it. Past 272K input tokens OpenAI bills the whole request
        # at 2x, so even the valve stays under it.
        assert summarizer.trigger == ("tokens", COMMS_SUMMARIZATION_CEILING_TOKENS)
        fold = create_comms_history_fold(llm)
        assert fold.trigger == ("tokens", COMMS_SUMMARIZATION_TRIGGER_TOKENS)
        assert fold.keep == ("tokens", COMMS_SUMMARIZATION_KEEP_TOKENS)
        assert fold.archive == "executor"
        assert COMMS_SUMMARIZATION_CEILING_TOKENS > COMMS_SUMMARIZATION_TRIGGER_TOKENS
        assert COMMS_SUMMARIZATION_CEILING_TOKENS < 272_000

    def test_subagent_stack_rides_its_own_llm(self) -> None:
        llm = _fake_llm()
        stack = create_subagent_middleware(
            chat_llm=llm, subagent=SubagentStackOptions(enabled=False)
        )
        compactor = next(mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware))
        assert compactor.summary_llm is llm


class TestCommsStackComposition:
    """Comms is the only tier whose text a person reads and the only one that delegates instead of acting."""

    def test_the_empty_completion_retry_is_the_innermost_middleware(self) -> None:
        """It has to see the raw completion; anything above it reads a reply the retry may still replace."""
        stack = create_comms_middleware(lookup_tools=frozenset(), chat_llm=_fake_llm())

        assert isinstance(stack[-1], EmptyCompletionRetryMiddleware)
        assert sum(isinstance(mw, EmptyCompletionRetryMiddleware) for mw in stack) == 1

    def test_comms_can_never_spawn_a_subagent(self) -> None:
        """Comms has no work tools by design — a spawn tool here would let the front door do the work."""
        stack = create_comms_middleware(lookup_tools=frozenset(), chat_llm=_fake_llm())

        assert not any(isinstance(mw, SubagentMiddleware) for mw in stack)


class ConfigCapturingModel(BindableToolsFakeModel):
    """Records the configurable with_config() binds, then answers as the fake it is."""

    captured: dict[str, object] = Field(default_factory=dict)

    def with_config(
        self, config: RunnableConfig | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, AIMessage]:
        self.captured.update(kwargs.get("configurable") or {})
        return self


class TestRequestConfigBinding:
    async def test_digest_is_invoked_with_the_request_configurable(self) -> None:
        """awrap_tool_call must bind the request's configurable onto the digest call, same as the model node."""
        capturing = ConfigCapturingModel(responses=[AIMessage(content="digest text")])

        mw = WorkspaceCompactionMiddleware(max_output_chars=1000, summary_llm=capturing)

        request = tool_call_request(
            ToolCall(name="search", args={}, id="call_1"),
            configurable={"user_id": "u1", "vfs_session_id": "conv1", "provider": "custom"},
            state={"messages": []},
        )

        async def handler(_req: ToolCallRequest) -> ToolMessage:
            return ToolMessage(content="x" * 5000, tool_call_id="call_1", name="search")

        with patch(
            "app.agents.middleware.compaction.write_session_file",
            new_callable=AsyncMock,
            side_effect=JuiceFSUnavailable("no mount"),
        ):
            result = await mw.awrap_tool_call(request, handler)

        assert capturing.captured["provider"] == "custom"
        assert capturing.captured["user_id"] == "u1"
        assert isinstance(result, ToolMessage)
        assert result.additional_kwargs["compaction_strategy"] == "llm_summary"


class TestStackConfigurationPropagation:
    """The factory's knobs must land on the middleware that consumes them."""

    @staticmethod
    def _stack(
        **kwargs: Any,
    ) -> tuple[
        LLMAccountingMiddleware | None,
        WorkspaceArchivingSummarizationMiddleware | None,
        WorkspaceCompactionMiddleware | None,
        list,
    ]:
        stack = create_middleware_stack(**kwargs)
        accounting = next((mw for mw in stack if isinstance(mw, LLMAccountingMiddleware)), None)
        summarizer = next(
            (mw for mw in stack if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)),
            None,
        )
        compactor = next(
            (mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware)), None
        )
        return accounting, summarizer, compactor, stack

    def test_thresholds_and_exclusions_reach_compaction(self) -> None:
        _, _, compactor, _ = self._stack(
            chat_llm=_fake_llm(),
            context=ContextOptions(
                compaction_threshold=0.77,
                max_output_chars=4321,
                compaction_excluded_tools={"tool_a"},
            ),
        )
        assert present(compactor).compaction_threshold == 0.77
        assert present(compactor).max_output_chars == 4321
        assert present(compactor).excluded_tools == {"tool_a"}

    def test_summarization_knobs_reach_summarization(self) -> None:
        _, summarizer, _, _ = self._stack(
            chat_llm=_fake_llm(),
            context=ContextOptions(
                summarization_trigger=("fraction", 0.42),
                summarization_keep=("tokens", 123),
                archive=None,
                summarization_prepare_at=77,
            ),
        )
        assert present(summarizer).trigger == ("fraction", 0.42)
        assert present(summarizer).keep == ("tokens", 123)
        assert present(summarizer).archive is None
        assert present(summarizer).run.prepare_at == 77

    def test_accounting_identity_per_agent(self) -> None:
        from app.agents.middleware.accounting import LLMAccountingMiddleware
        from app.constants.llm import EXECUTOR_SEGMENT_STEPS

        stack = create_executor_middleware(chat_llm=_fake_llm())
        accounting = next(mw for mw in stack if isinstance(mw, LLMAccountingMiddleware))
        assert accounting.agent_name == "executor_agent"
        assert accounting.recursion_limit == EXECUTOR_SEGMENT_STEPS

    def test_a_subagent_meters_under_its_own_name(self) -> None:
        """Without its own name, every one of ~35 integration subagents meters as provider_subagent."""
        from app.agents.middleware.accounting import LLMAccountingMiddleware

        stack = create_subagent_middleware(
            chat_llm=_fake_llm(),
            agent_name="gmail_agent",
            subagent=SubagentStackOptions(enabled=False),
        )
        accounting = next(mw for mw in stack if isinstance(mw, LLMAccountingMiddleware))
        assert accounting.agent_name == "gmail_agent"

    def test_an_unnamed_subagent_still_meters_as_the_generic_bucket(self) -> None:
        """An unnamed sub-subagent stack keeps the generic bucket rather than crashing or going unattributed."""
        from app.agents.middleware.accounting import LLMAccountingMiddleware

        stack = create_subagent_middleware(
            chat_llm=_fake_llm(), subagent=SubagentStackOptions(enabled=False)
        )
        accounting = next(mw for mw in stack if isinstance(mw, LLMAccountingMiddleware))
        assert accounting.agent_name == "provider_subagent"

    def test_subagent_exclusions_are_the_union(self) -> None:
        stack = create_subagent_middleware(
            chat_llm=_fake_llm(), subagent=SubagentStackOptions(enabled=False)
        )
        compactor = next(mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware))
        assert compactor.excluded_tools == COMPACTION_EXCLUSIONS
        assert compactor.max_output_records == RECORD_LIMITED_TOOLS

    def test_comms_accounting_name(self) -> None:
        from app.agents.middleware.accounting import LLMAccountingMiddleware

        stack = create_comms_middleware(lookup_tools=frozenset(), chat_llm=_fake_llm())
        accounting = next(mw for mw in stack if isinstance(mw, LLMAccountingMiddleware))
        assert accounting.agent_name == "comms_agent"

    def test_disabled_flags_leave_no_middleware(self) -> None:
        _, summarizer, compactor, _ = self._stack(
            chat_llm=_fake_llm(), context=ContextOptions(summarize=False, compact=False)
        )
        assert summarizer is None and compactor is None


class TestBuildGraphChatLlmPassThrough:
    async def test_comms_graph_hands_its_llm_to_the_middleware(self) -> None:
        """build_comms_graph must forward chat_llm into create_comms_middleware."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from app.agents.core.graph_builder import build_graph as bg
        from tests.e2e._harness.graph_run import scripted_model

        captured: dict = {}

        def spy(lookup_tools, chat_llm=None):
            captured["chat_llm"] = chat_llm
            captured["lookup_tools"] = lookup_tools
            return create_comms_middleware(
                lookup_tools=lookup_tools, chat_llm=cast("LanguageModelLike", chat_llm)
            )

        def _capture(**kwargs):
            captured_mw = kwargs
            return MagicMock(compile=MagicMock(return_value=MagicMock())), captured_mw

        from app.agents.tools.core.registry import init_tool_registry
        from app.core.lazy_loader import providers

        if not providers.is_initialized("tool_registry"):
            init_tool_registry()

        from langgraph.store.memory import InMemoryStore

        llm = scripted_model(["hi"])
        with (
            patch.object(bg, "get_catalog_store", AsyncMock(return_value=InMemoryStore())),
            patch.object(bg, "get_checkpointer_manager", AsyncMock(return_value=None)),
            patch.object(bg, "create_agent", new=MagicMock(return_value=MagicMock())),
            patch.object(bg, "create_comms_middleware", new=spy),
        ):
            async with bg.build_comms_graph(chat_llm=llm, in_memory_checkpointer=True) as _:
                pass

        assert captured["chat_llm"] is llm
        assert captured["lookup_tools"] == {"web_search_tool", "fetch_webpages", "get_weather"}


class TestSpawnWiring:
    """Every SubagentStackOptions field must land on SubagentMiddlewareConfig, not silently fall back to a default."""

    @staticmethod
    def _wired() -> tuple[
        SubagentMiddleware, BaseChatModel, ToolRuntimeConfig, dict[str, BaseTool]
    ]:
        chat_llm = _fake_llm()
        runtime = ToolRuntimeConfig(initial_tool_names=["read"], enable_retrieve_tools=False)
        registry = {"spawnable": _spawnable_tool}
        stack = create_middleware_stack(
            chat_llm=chat_llm,
            subagent=SubagentStackOptions(
                enabled=True,
                tools=[_spawnable_tool],
                registry=registry,
                excluded_tools={"handoff"},
                tool_space="gmail",
                tool_runtime_config=runtime,
            ),
        )
        spawner = next((mw for mw in stack if isinstance(mw, SubagentMiddleware)), None)
        assert isinstance(spawner, SubagentMiddleware)
        return spawner, chat_llm, runtime, registry

    def test_every_spawn_field_reaches_the_middleware(self) -> None:
        spawner, chat_llm, runtime, registry = self._wired()

        assert spawner._llm is chat_llm
        assert spawner._available_tools == [_spawnable_tool]
        assert spawner._tool_registry == registry
        # SubagentMiddleware adds spawn_subagent itself; the caller's exclusion
        # must survive alongside it rather than replace or be replaced by it.
        assert spawner._excluded_tools == {"handoff", "spawn_subagent"}
        assert spawner._tool_space == "gmail"
        assert spawner._tool_runtime_config is runtime
        assert callable(spawner._spawn_middleware_factory)

    def test_the_full_stack_is_this_exact_sequence(self) -> None:
        """Order is the contract: accounting outside, HIL gate before side effects, loop guard sees raw results."""
        stack = create_middleware_stack(
            chat_llm=_fake_llm(),
            subagent=SubagentStackOptions(enabled=True),
        )

        assert _types(stack) == [
            LLMAccountingMiddleware,
            HILApprovalMiddleware,
            SubagentMiddleware,
            WorkspaceArchivingSummarizationMiddleware,
            WorkspaceCompactionMiddleware,
            MediaDescriptionMiddleware,
            LoopGuardMiddleware,
        ]

    def test_the_spawn_factory_builds_a_child_that_cannot_spawn_again(self) -> None:
        """A sub-subagent must not get spawn rights of its own, or a spawn tree can recurse without bound."""
        spawner, *_ = self._wired()

        child = present(spawner._spawn_middleware_factory)("gmail")

        assert _types(child) == [
            LLMAccountingMiddleware,
            HILApprovalMiddleware,
            WorkspaceArchivingSummarizationMiddleware,
            WorkspaceCompactionMiddleware,
            MediaDescriptionMiddleware,
            LoopGuardMiddleware,
        ]

    def test_the_spawn_factory_hands_the_child_its_space(self, monkeypatch) -> None:
        """The child stack is built for the space the spawn runs in, not a default."""
        from app.agents.middleware import factory as factory_mod

        captured: dict[str, Any] = {}

        def spy(**kwargs: Any) -> list:
            captured.update(kwargs)
            return []

        spawner, chat_llm, *_ = self._wired()
        monkeypatch.setattr(factory_mod, "create_subagent_middleware", spy)

        assert present(spawner._spawn_middleware_factory)("gmail") == []
        assert captured == {
            "chat_llm": chat_llm,
            "agent_name": "spawned_subagent",
            "subagent": SubagentStackOptions(enabled=False, tool_space="gmail"),
        }


class TestLoopGuardWiring:
    @staticmethod
    def _guard(**kwargs: Any) -> LoopGuardMiddleware:
        stack = create_middleware_stack(chat_llm=_fake_llm(), **kwargs)
        guard = next((mw for mw in stack if isinstance(mw, LoopGuardMiddleware)), None)
        assert isinstance(guard, LoopGuardMiddleware)
        return guard

    def test_the_default_stack_carries_the_loop_guard(self) -> None:
        """No build-time mode: whether it may block is read per call from the run's execution_mode."""
        assert self._guard()

    def test_disabling_the_loop_guard_leaves_it_out(self) -> None:
        stack = create_middleware_stack(
            chat_llm=_fake_llm(), loop_guard=LoopGuardOptions(enabled=False)
        )
        assert not any(isinstance(mw, LoopGuardMiddleware) for mw in stack)


def _spy_on_stack(monkeypatch) -> dict[str, Any]:
    """Capture the arguments a tier factory hands to create_middleware_stack."""
    from app.agents.middleware import factory as factory_mod

    captured: dict[str, Any] = {}

    def spy(**kwargs: Any) -> list:
        captured.update(kwargs)
        return []

    monkeypatch.setattr(factory_mod, "create_middleware_stack", spy)
    return captured


class TestExecutorStackComposition:
    """The executor is the only tier that both spawns subagents and must collect them."""

    @staticmethod
    def _executor(chat_llm: BaseChatModel, runtime, registry) -> list:
        return create_executor_middleware(
            chat_llm=chat_llm,
            subagent=SubagentStackOptions(
                tools=[_spawnable_tool],
                registry=registry,
                excluded_tools={"handoff"},
                tool_runtime_config=runtime,
            ),
        )

    def test_the_executor_stack_is_this_exact_sequence(self) -> None:
        stack = self._executor(_fake_llm(), ToolRuntimeConfig(), {})

        assert _types(stack) == [
            OpeningActivationsMiddleware,
            BrowserSessionToolsMiddleware,
            BrowserStopMiddleware,
            LLMAccountingMiddleware,
            HILApprovalMiddleware,
            SubagentMiddleware,
            WorkspaceArchivingSummarizationMiddleware,
            WorkspaceCompactionMiddleware,
            MediaDescriptionMiddleware,
            LoopGuardMiddleware,
            ToolDedupeMiddleware,
        ]

    def test_the_executor_spawn_wiring_reaches_the_middleware(self) -> None:
        chat_llm = _fake_llm()
        runtime = ToolRuntimeConfig(initial_tool_names=["bash"])
        registry = {"spawnable": _spawnable_tool}

        stack = self._executor(chat_llm, runtime, registry)
        spawner = next(mw for mw in stack if isinstance(mw, SubagentMiddleware))

        assert spawner._llm is chat_llm
        assert spawner._available_tools == [_spawnable_tool]
        assert spawner._tool_registry == registry
        assert spawner._excluded_tools == {"handoff", "spawn_subagent"}
        assert spawner._tool_runtime_config is runtime

    def test_the_executor_compacts_everything_but_the_self_bounded_tools(self) -> None:
        """The exclusion set is a union: coding tools are capped, spawn_subagent digests, the newest page is acted on."""
        stack = self._executor(_fake_llm(), ToolRuntimeConfig(), {})
        compactor = next(mw for mw in stack if isinstance(mw, WorkspaceCompactionMiddleware))

        assert compactor.excluded_tools == COMPACTION_EXCLUSIONS

    def test_the_executor_delegates_the_exact_options(self, monkeypatch) -> None:
        captured = _spy_on_stack(monkeypatch)
        chat_llm = _fake_llm()
        runtime = ToolRuntimeConfig(initial_tool_names=["bash"])
        registry = {"spawnable": _spawnable_tool}

        self._executor(chat_llm, runtime, registry)

        assert captured == {
            "agent_name": "executor_agent",
            "chat_llm": chat_llm,
            "accounting": AccountingOptions(recursion_limit=EXECUTOR_SEGMENT_STEPS),
            "subagent": SubagentStackOptions(
                enabled=True,
                tools=[_spawnable_tool],
                registry=registry,
                excluded_tools={"handoff"},
                tool_runtime_config=runtime,
            ),
            "context": ContextOptions(
                compaction_excluded_tools=COMPACTION_EXCLUSIONS,
            ),
        }


class TestCommsAndSubagentDelegation:
    def test_comms_delegates_the_exact_options(self, monkeypatch) -> None:
        """Unified comms never spawns, compacts direct tool outputs, and excludes discovery tools."""
        from app.agents.middleware.factory import (
            COMMS_COMPACTION_MAX_OUTPUT_CHARS,
            TOOL_DISCOVERY_TOOL_NAMES,
        )

        captured = _spy_on_stack(monkeypatch)
        llm = _fake_llm()

        create_comms_middleware(lookup_tools=frozenset(), chat_llm=llm)

        assert captured == {
            "agent_name": "comms_agent",
            "chat_llm": llm,
            "subagent": SubagentStackOptions(enabled=False),
            "context": ContextOptions(
                compact=True,
                archive="read_tool",
                max_output_chars=COMMS_COMPACTION_MAX_OUTPUT_CHARS,
                compaction_excluded_tools=set(TOOL_DISCOVERY_TOOL_NAMES),
                summarization_trigger=("tokens", COMMS_SUMMARIZATION_CEILING_TOKENS),
                summarization_keep=("tokens", COMMS_SUMMARIZATION_KEEP_TOKENS),
                summarization_prepare_at=None,
                summarization_append_up_to=WORKER_SUMMARY_APPEND_MAX_TOKENS,
            ),
        }

    def test_the_comms_stack_is_this_exact_sequence(self) -> None:
        from app.agents.middleware.tool_dedupe import ToolDedupeMiddleware

        assert _types(create_comms_middleware(lookup_tools=frozenset(), chat_llm=_fake_llm())) == [
            LLMAccountingMiddleware,
            HILApprovalMiddleware,
            WorkspaceArchivingSummarizationMiddleware,
            WorkspaceCompactionMiddleware,
            MediaDescriptionMiddleware,
            LoopGuardMiddleware,
            InterruptedLookupsMiddleware,
            ToolDedupeMiddleware,
            # Innermost: the empty-completion retry runs closest to the model,
            # so the turn delivers the reply the user will actually get.
            EmptyCompletionRetryMiddleware,
        ]

    def test_a_subagent_summarizes_its_own_history(self) -> None:
        """Without summarization, production subagent runs averaged 91k input tokens per call against 43k elsewhere."""
        llm = _fake_llm()

        stack = create_subagent_middleware(
            chat_llm=llm, subagent=SubagentStackOptions(enabled=False)
        )
        summarizer = next(
            (mw for mw in stack if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)), None
        )

        assert isinstance(summarizer, WorkspaceArchivingSummarizationMiddleware)
        assert _summary_llm(summarizer) is llm

    def test_a_subagent_delegates_the_exact_options(self, monkeypatch) -> None:
        """Everything the caller passed reaches the stack verbatim — except enabled, which is forced off below."""
        captured = _spy_on_stack(monkeypatch)
        llm = _fake_llm()
        options = SubagentStackOptions(enabled=True, tool_space="gmail")

        create_subagent_middleware(chat_llm=llm, agent_name="gmail_agent", subagent=options)

        assert captured == {
            "agent_name": "gmail_agent",
            "chat_llm": llm,
            "subagent": replace(options, enabled=False),
            "context": ContextOptions(
                summarize=True, compact=True, compaction_excluded_tools=COMPACTION_EXCLUSIONS
            ),
        }

    def test_a_subagent_can_never_spawn_however_it_was_asked_to(self, monkeypatch) -> None:
        """Only the executor spawns."""
        captured = _spy_on_stack(monkeypatch)

        create_subagent_middleware(
            chat_llm=_fake_llm(),
            agent_name="gmail_agent",
            subagent=SubagentStackOptions(enabled=True, tool_space="gmail"),
        )

        assert captured["subagent"].enabled is False


def test_compaction_excluded_tools_are_explicit_and_self_bounded() -> None:
    """Every tool bypassing compaction must stay explicitly listed and bounded in its own module."""
    from app.agents.core.subagents.delegation import MAX_SUBAGENT_RESULT_CHARS
    from app.constants.execute import ARGS_SCHEMA_MAX_CHARS
    from app.constants.llm import CODING_TOOL_NAMES
    from app.constants.mcp import ACTIVATION_TOOL_INDEX_MAX
    from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES

    expected = {"spawn_subagent"} | CODING_TOOL_NAMES | TOOL_DISCOVERY_TOOL_NAMES
    executor_stack = create_executor_middleware(chat_llm=_fake_llm())
    subagent_stack = create_subagent_middleware(
        chat_llm=_fake_llm(), subagent=SubagentStackOptions(enabled=False)
    )
    exec_compactor = next(
        mw for mw in executor_stack if isinstance(mw, WorkspaceCompactionMiddleware)
    )
    sub_compactor = next(
        mw for mw in subagent_stack if isinstance(mw, WorkspaceCompactionMiddleware)
    )

    assert exec_compactor.excluded_tools == expected
    assert sub_compactor.excluded_tools == expected
    assert MAX_SUBAGENT_RESULT_CHARS <= 16_000
    assert DEFAULT_HEAD_BYTES + DEFAULT_TAIL_BYTES <= 12 * 1024
    assert ARGS_SCHEMA_MAX_CHARS <= 2_500
    assert ACTIVATION_TOOL_INDEX_MAX <= 60
