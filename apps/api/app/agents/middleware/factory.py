"""Factory functions for the standard agent middleware stack (executor, comms, subagents).

Centralized here so build_graph.py and base_subagent.py share one
configuration. Summarization and compaction receive the graph's own
chat_llm and invoke it inside the graph, where the ambient request config
routes them to the same model the conversation is using.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import cast

from langchain.agents.middleware.summarization import ContextSize
from langchain_core.language_models import BaseChatModel, LanguageModelLike
from langchain_core.tools import BaseTool

from app.agents.middleware.accounting import LLMAccountingMiddleware
from app.agents.middleware.browser_session_tools import BrowserSessionToolsMiddleware
from app.agents.middleware.browser_stop import BrowserStopMiddleware
from app.agents.middleware.compaction import ToolRules, WorkspaceCompactionMiddleware
from app.agents.middleware.empty_completion import EmptyCompletionRetryMiddleware
from app.agents.middleware.hil_approval import HILApprovalMiddleware
from app.agents.middleware.interrupted_lookups import InterruptedLookupsMiddleware
from app.agents.middleware.loop_guard import LoopGuardMiddleware
from app.agents.middleware.media import MediaDescriptionMiddleware
from app.agents.middleware.opening_activations import OpeningActivationsMiddleware
from app.agents.middleware.subagent import SubagentMiddleware, SubagentMiddlewareConfig
from app.agents.middleware.summarization import (
    ArchiveReader,
    RunFolds,
    WorkspaceArchivingSummarizationMiddleware,
)
from app.agents.middleware.tool_dedupe import ToolDedupeMiddleware
from app.agents.tools.core.tool_runtime_config import ToolRuntimeConfig
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import COMMS_AGENT_NAME, SPAWN_AGENT_NAME
from app.constants.llm import (
    AGENT_RECURSION_LIMIT,
    CODING_TOOL_NAMES,
    DEFAULT_MAX_TOKENS,
    EXECUTOR_SEGMENT_STEPS,
)
from app.constants.log_tags import LogTag
from app.constants.offload import OFFLOAD_MIN_MESSAGES
from app.constants.summarization import (
    COMMS_SUMMARIZATION_CEILING_TOKENS,
    COMMS_SUMMARIZATION_KEEP_TOKENS,
    COMMS_SUMMARIZATION_TRIGGER_TOKENS,
    COMPACTION_LLM_DIGEST_MIN_CHARS,
    COMPACTION_MAX_OUTPUT_CHARS,
    COMPACTION_THRESHOLD,
    WORKER_FOLD_KEEP_TOKENS,
    WORKER_FOLD_PREPARE_TOKENS,
    WORKER_FOLD_TRIGGER_TOKENS,
    WORKER_SUMMARY_APPEND_MAX_TOKENS,
)
from app.models.agent_models import AgentMiddlewareStack
from shared.py.wide_events import log

SPAWN_SUBAGENT_TOOL = {"spawn_subagent"}
# Comms bounds large direct tool outputs at creation time (before they enter the
# prompt prefix) so long multi-turn threads keep 100% prefix-cache hit rate instead
# of mutating historical ToolMessages mid-thread. Executor keeps COMPACTION_MAX_OUTPUT_CHARS.
COMMS_COMPACTION_MAX_OUTPUT_CHARS = 12_000
# Tool-discovery results are already self-bounded by ARGS_SCHEMA_MAX_CHARS and
# ACTIVATION_TOOL_INDEX_MAX; compacting them forces extra grep/read round trips.
TOOL_DISCOVERY_TOOL_NAMES = frozenset(
    {ACTIVATE_INTEGRATION_TOOL_NAME, "retrieve_tools", "get_tool_schema"}
)

# Gmail fetches spill to a mineable JSONL file once they carry more messages than
# this, however few chars they are, so a metadata-only scan stays out of context.
RECORD_LIMITED_TOOLS: Mapping[str, int] = {
    "GMAIL_FETCH_MESSAGES": OFFLOAD_MIN_MESSAGES,
    "GMAIL_FETCH_THREAD": OFFLOAD_MIN_MESSAGES,
}


@dataclass(frozen=True)
class AccountingOptions:
    """LLMAccountingMiddleware knobs; enabled=False leaves it out."""

    enabled: bool = True
    recursion_limit: int = AGENT_RECURSION_LIMIT


@dataclass(frozen=True)
class SubagentStackOptions:
    """SubagentMiddleware wiring; enabled=False leaves it out."""

    enabled: bool = False
    tools: list[BaseTool] | None = None
    registry: Mapping[str, BaseTool] | None = None
    excluded_tools: set[str] | None = None
    tool_space: str = "general"
    tool_runtime_config: ToolRuntimeConfig | None = None
    #: Carry the parent's bound tools into each spawn (integration activation).
    inherit_parent_tools: bool = False


@dataclass(frozen=True)
class ContextOptions:
    """Summarization and compaction knobs; summarize / compact include the respective middleware.

    The defaults are the worker tiers' context bound; comms passes its own.
    """

    summarize: bool = True
    compact: bool = True
    summarization_trigger: ContextSize = ("tokens", WORKER_FOLD_TRIGGER_TOKENS)
    summarization_keep: ContextSize = ("tokens", WORKER_FOLD_KEEP_TOKENS)
    #: History tokens at which the summary starts in the background; None writes it inline.
    summarization_prepare_at: int | None = WORKER_FOLD_PREPARE_TOKENS
    #: Size up to which a summary is only appended to; None rewrites it on every fold.
    summarization_append_up_to: int | None = WORKER_SUMMARY_APPEND_MAX_TOKENS
    #: Where this agent can recover archive detail; None disables archiving.
    archive: ArchiveReader | None = "read_tool"
    compaction_threshold: float = COMPACTION_THRESHOLD
    max_output_chars: int = COMPACTION_MAX_OUTPUT_CHARS
    llm_digest_min_chars: int = COMPACTION_LLM_DIGEST_MIN_CHARS
    compaction_excluded_tools: set[str] | None = None


@dataclass(frozen=True)
class LoopGuardOptions:
    """LoopGuardMiddleware knobs; enabled=False leaves it out.

    What it blocks is decided per call from the run's execution_mode, never
    here: the executor graph is a per-process singleton shared by both run kinds.
    """

    enabled: bool = True


def create_middleware_stack(
    *,
    agent_name: str = "agent",
    chat_llm: LanguageModelLike | None,
    accounting: AccountingOptions = AccountingOptions(),
    subagent: SubagentStackOptions = SubagentStackOptions(),
    context: ContextOptions = ContextOptions(),
    loop_guard: LoopGuardOptions = LoopGuardOptions(),
) -> AgentMiddlewareStack:
    """Create the standard middleware stack for agents.

    agent_name carries accounting and log attribution; chat_llm is the
    graph's own model: it summarizes, digests compacted outputs, and runs
    every child the spawner starts. Returns middleware in execution order.
    """
    middleware: AgentMiddlewareStack = []

    # Emits `llm_call` wide events + recursion high-water-mark signals.
    # Inserted FIRST so it observes every model call in and out.
    if accounting.enabled:
        middleware.append(
            LLMAccountingMiddleware(
                agent_name=agent_name,
                recursion_limit=accounting.recursion_limit,
            )
        )
        log.debug(f"{LogTag.AGENT} LLMAccountingMiddleware enabled", agent_name=agent_name)
        log.set(
            middleware_stack={
                "agent_name": agent_name,
                "accounting_enabled": True,
            }
        )

    # HIL approval gate — outermost tool-call wrapper so no other middleware
    # runs a side effect before the user decides. A no-op unless HIL is on.
    middleware.append(HILApprovalMiddleware())
    log.debug(f"{LogTag.AGENT} HILApprovalMiddleware enabled", agent_name=agent_name)

    # SubagentMiddleware - spawn_subagent tool for parallel/focused work
    if subagent.enabled:
        spawner = SubagentMiddleware(
            SubagentMiddlewareConfig(
                llm=chat_llm,
                available_tools=subagent.tools,
                tool_registry=subagent.registry,
                excluded_tool_names=subagent.excluded_tools,
                tool_space=subagent.tool_space,
                tool_runtime_config=subagent.tool_runtime_config,
                inherit_parent_tools=subagent.inherit_parent_tools,
                spawn_middleware_factory=lambda space: create_subagent_middleware(
                    # The child runs on the spawner's model, so it folds with it too.
                    chat_llm=chat_llm,
                    agent_name=SPAWN_AGENT_NAME,
                    # No enabled=True here: a spawned child must not spawn again,
                    # and SubagentStackOptions defaults to enabled=False.
                    subagent=SubagentStackOptions(tool_space=space),
                ),
            )
        )
        middleware.append(spawner)
        log.debug(f"{LogTag.AGENT} SubagentMiddleware enabled with spawn_subagent tool")

    if context.summarize:
        summarization = WorkspaceArchivingSummarizationMiddleware(
            # The configurable-alternatives wrapper is a Runnable, not a
            # BaseChatModel; LangChain only ever calls .ainvoke/.profile on it.
            model=cast("BaseChatModel", chat_llm),
            trigger=context.summarization_trigger,
            keep=context.summarization_keep,
            archive=context.archive,
            run=RunFolds(
                agent_name, context.summarization_prepare_at, context.summarization_append_up_to
            ),
        )
        middleware.append(summarization)
        log.debug(
            f"{LogTag.AGENT} Summarization middleware enabled",
            summarization_trigger=context.summarization_trigger,
            summarization_keep=context.summarization_keep,
        )

    # Compaction middleware (always available, but respects enable flag). It also
    # binds query_json/grep when a tool output is offloaded.
    if context.compact:
        compaction = WorkspaceCompactionMiddleware(
            compaction_threshold=context.compaction_threshold,
            max_output_chars=context.max_output_chars,
            context_window=DEFAULT_MAX_TOKENS,
            tool_rules=ToolRules(
                excluded=context.compaction_excluded_tools, max_records=RECORD_LIMITED_TOOLS
            ),
            summary_llm=chat_llm,
            llm_digest_min_chars=context.llm_digest_min_chars,
        )
        middleware.append(compaction)
        log.debug(
            f"{LogTag.AGENT} Compaction middleware enabled",
            compaction_threshold=context.compaction_threshold,
        )

    # Inner to compaction, so the description is attached before compaction
    # inspects the result. No enable flag: it no-ops without media.
    middleware.append(MediaDescriptionMiddleware())
    log.debug(f"{LogTag.AGENT} Media description middleware enabled", agent_name=agent_name)

    # Added LAST so it sits innermost, observing the raw tool result before
    # compaction/summarization transform it.
    if loop_guard.enabled:
        middleware.append(LoopGuardMiddleware())
        log.debug(f"{LogTag.AGENT} Loop guard middleware enabled", agent_name=agent_name)

    return middleware


def create_executor_middleware(
    *,
    chat_llm: LanguageModelLike | None,
    subagent: SubagentStackOptions | None = None,
) -> AgentMiddlewareStack:
    """Create middleware stack for the executor agent: SubagentMiddleware plus summarization/compaction.

    The executor's SubagentMiddleware needs its tool_registry set after
    creation via set_tools(), since the registry isn't available at factory time.
    """
    stack = create_middleware_stack(
        agent_name="executor_agent",
        chat_llm=chat_llm,
        accounting=AccountingOptions(recursion_limit=EXECUTOR_SEGMENT_STEPS),
        # The executor is the tier that spawns, so enablement is not the caller's to choose.
        subagent=replace(subagent or SubagentStackOptions(), enabled=True),
        context=ContextOptions(
            compaction_excluded_tools=SPAWN_SUBAGENT_TOOL
            | CODING_TOOL_NAMES
            | TOOL_DISCOVERY_TOOL_NAMES
        ),
    )
    # Outermost tool-call wrappers: they rewrite the thread only after every other
    # middleware (HIL, compaction, the loop guard) has handled the raw result.
    return [
        # Outermost model-call wrapper: the step it answers never reaches a model or its books.
        OpeningActivationsMiddleware(),
        BrowserSessionToolsMiddleware(),
        BrowserStopMiddleware(),
        *stack,
        # Innermost tool-call wrapper: deduplicates exact repeated read-only lookups
        # within one run while keeping LoopGuardMiddleware's repeat counters intact.
        ToolDedupeMiddleware(),
    ]


def create_comms_middleware(
    lookup_tools: frozenset[str], chat_llm: LanguageModelLike
) -> AgentMiddlewareStack:
    """Create the middleware stack for the unified comms agent.

    Direct everyday tool calls pass through HIL approval, workspace compaction, and
    in-run read deduplication; lookup_tools close once the user interrupts the run,
    so the new message is answered now.
    """
    stack = create_middleware_stack(
        agent_name=COMMS_AGENT_NAME,
        chat_llm=chat_llm,
        subagent=SubagentStackOptions(enabled=False),
        context=ContextOptions(
            compact=True,
            archive="read_tool",
            max_output_chars=COMMS_COMPACTION_MAX_OUTPUT_CHARS,
            compaction_excluded_tools=set(TOOL_DISCOVERY_TOOL_NAMES),
            # Settled turns fold in the background at the trigger; inline only past the ceiling.
            summarization_trigger=("tokens", COMMS_SUMMARIZATION_CEILING_TOKENS),
            summarization_keep=("tokens", COMMS_SUMMARIZATION_KEEP_TOKENS),
            summarization_prepare_at=None,
            summarization_append_up_to=WORKER_SUMMARY_APPEND_MAX_TOKENS,
        ),
    )
    stack.append(InterruptedLookupsMiddleware(lookup_tools))
    # Innermost tool-call wrapper: deduplicates exact repeated read-only lookups
    # within one direct-execution run while keeping EmptyCompletionRetryMiddleware
    # at the end of create_comms_middleware (before narrator/continuity).
    stack.append(ToolDedupeMiddleware())
    # Innermost of all model-call wrappers here: the retry has to happen before
    # anything reads the completion, so what the turn delivers is the model's
    # real reply rather than the silence that preceded it.
    stack.append(EmptyCompletionRetryMiddleware())
    log.debug(f"{LogTag.AGENT} EmptyCompletionRetryMiddleware enabled", agent_name=COMMS_AGENT_NAME)
    return stack


def create_comms_history_fold(
    chat_llm: LanguageModelLike | None,
) -> WorkspaceArchivingSummarizationMiddleware:
    """Return the summarizer that folds a settled comms thread past its budget, off any reply's path."""
    return WorkspaceArchivingSummarizationMiddleware(
        model=cast("BaseChatModel", chat_llm),
        trigger=("tokens", COMMS_SUMMARIZATION_TRIGGER_TOKENS),
        keep=("tokens", COMMS_SUMMARIZATION_KEEP_TOKENS),
        archive="executor",
        run=RunFolds(COMMS_AGENT_NAME, append_up_to=WORKER_SUMMARY_APPEND_MAX_TOKENS),
    )


def create_subagent_middleware(
    *,
    chat_llm: LanguageModelLike | None,
    agent_name: str = "provider_subagent",
    subagent: SubagentStackOptions = SubagentStackOptions(),
) -> AgentMiddlewareStack:
    """Create the middleware stack for worker subagents.

    Summarization stays on: compaction alone cannot bound accumulated
    history, and the result is read from the finish_task call, never from
    replayed history. Subagents can never spawn; nesting stops one tier
    below the executor.
    """
    # Only the executor spawns; whatever a caller passed, a subagent's stack
    # never carries the spawn middleware (see the docstring).
    child_subagent = replace(subagent, enabled=False)
    return create_middleware_stack(
        agent_name=agent_name,
        chat_llm=chat_llm,
        subagent=child_subagent,
        context=ContextOptions(
            compaction_excluded_tools=SPAWN_SUBAGENT_TOOL
            | CODING_TOOL_NAMES
            | TOOL_DISCOVERY_TOOL_NAMES,
        ),
    )
