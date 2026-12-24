"""Workspace-archiving summarization middleware.

Summarizes only the conversation (never GAIA's prompt slots), and archives the
full message history to the persistent workspace first. The agent can recover
any detail from /workspace/sessions/{conv}/archives/... — with its own read tool,
or, for a tier that has none, by asking the executor to read it.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
import json
from typing import Literal, TypedDict, cast, override
from uuid import uuid4

from langchain.agents.middleware import SummarizationMiddleware
from langchain.agents.middleware.summarization import (
    ContextSize,
    TokenCounter,
    TriggerClause,
)
from langchain.agents.middleware.types import AgentState
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    MessageLikeRepresentation,
    RemoveMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.messages.ai import OutputTokenDetails, UsageMetadata
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.runnables import RunnableConfig, ensure_config
from langchain_core.runnables.config import merge_configs
from langgraph.config import get_config
from langgraph.runtime import Runtime

from app.agents.context.slots import (
    LEADING_SLOTS,
    SUMMARY_SOURCE,
    is_conversation_summary,
    is_gaia_authored_note,
    slot_of,
)
from app.agents.core.delegation_window import running_turn_start
from app.agents.core.outcome_review import WorkRecord, record_folded_work
from app.agents.llm.client import SILENT_LLM_CONFIG, LLMInvokeOptions, ainvoke_llm
from app.agents.llm.lane import run_input_window
from app.agents.llm.multimodal import extract_text_content
from app.agents.llm.wire import ModelRunnable
from app.agents.middleware.runtime_adapter import BigtoolRuntime, GaiaAgentState, ModelAt
from app.agents.tools.step_tools import format_work_list
from app.constants.llm_ledger import FOLD_LABEL
from app.constants.log_tags import LogTag
from app.constants.summarization import SUMMARY_INPUT_BUDGET_FRACTION
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.services.storage import JuiceFSUnavailable, write_session_file
from shared.py.wide_events import log

# Sent as the last message of the run's own request, so the conversation it speaks of is above
# it and is read from the prompt cache. {kept} and {progress} are filled per fold.
CONVERSATION_SUMMARY_PROMPT = """[Notice from GAIA's runtime, not from the user: the conversation above no longer fits in memory. Stop working on it for this one reply and call no tools. Write the record that replaces the messages above. Anything you leave out is gone.]

If the conversation opens with an earlier summary, that summary is part of the record: carry every fact and identifier in it forward into yours, merged with what came after, unless a later message corrects it.
{kept}
Write a factual record:
- Each thing the user asked, and whether GAIA finished it. A request GAIA answered is finished: record it as done, with the substance of the answer (the names, numbers, subjects and dates it reported).
- What the user told GAIA about themselves, their plans and preferences: names, people, dates, places, numbers, decisions.
- What GAIA did and found: the tools it used and what they returned, stated as findings. Do not copy message bodies, logs or long result text.
- When a tool returned records (messages, events, tasks, rows), one line for every record: every identifier and number in it, who, when, and what it says in a few words. Write the irrelevant ones too, and never describe a group of records in place of listing it: later steps have only this record to go on.
- Every identifier needed to find something again, exactly as written: message, thread, event and record ids, ticket and PR numbers, links, file paths, account names.
- Anything explicitly left unresolved in an older request, stated as a fact ("not done yet: ...").
{progress}
Rules:
- Past tense, plain statements. No goals, plans, advice or instructions to anyone.
- Never record a request as unfinished when GAIA delivered an answer to it.
- Leave out GAIA's own operating rules, formatting conventions and persona, and what its runtime wrote into the conversation: the clock, the app the user is on, recalled memories. Only what happened in the conversation.
- Keep specifics exact. Drop small talk and repetition.
- Write it the way a sharp person takes notes: short, direct sentences or a flat list, plain words, no filler.

Reply with the record only."""

_KEPT_MESSAGES = """
These messages stay in the conversation word for word, so leave them out of the record:
{openings}
"""

_PROGRESS = """- End with a line "Progress on the current request:" followed by each step already done toward the last request above and what it returned, with its identifiers, stated as done. Record what is still missing as a fact ("not fetched yet: ..."), never as an instruction.
"""

#: How much of a kept message the summarizer is shown to know it by.
_OPENING_CHARS = 160


class SummaryUpdate(TypedDict):
    """A fold's state update: the summary message, a tombstone per message it folds away, and the work it took out."""

    messages: list[AnyMessage | RemoveMessage]
    work_log: list[WorkRecord]


# Who can reach the archive. The executor has the read tool; comms does not, so
# its summary routes recovery through the executor instead of naming a tool the
# model cannot call.
ArchiveReader = Literal["read_tool", "executor"]

_ARCHIVE_HINTS: dict[ArchiveReader, str] = {
    "read_tool": "Use the `read` tool to recover detail.",
    "executor": (
        "If you need detail that is not in this summary, use `call_executor` "
        "and ask the executor to read that file with its `read` tool."
    ),
}


class ArchivedToolCall(TypedDict):
    """A tool call as recorded in the workspace archive JSON."""

    id: str | None
    name: str | None
    args: dict[str, object] | None


class ArchivedMessage(TypedDict, total=False):
    """One conversation message as recorded in the workspace archive JSON."""

    type: str
    content: str
    tool_calls: list[ArchivedToolCall]
    tool_call_id: str
    name: str | None


#: Marks the call's own run as a summary's, on top of what the fold's caller configured.
_SUMMARY_METADATA: RunnableConfig = {"metadata": {"lc_source": SUMMARY_SOURCE}}


def _without_encrypted_reasoning(
    message: MessageLikeRepresentation,
) -> tuple[MessageLikeRepresentation, int]:
    """Return message less its encrypted reasoning, and the tokens that reasoning is billed as.

    The whole message and zero when it carries none, or its provider reported no count.
    """
    if not isinstance(message, AIMessage) or not isinstance(message.content, list):
        return message, 0
    shown = [
        block
        for block in message.content
        if not (isinstance(block, dict) and "encrypted_content" in block)
    ]
    usage: UsageMetadata | None = message.usage_metadata
    details: OutputTokenDetails = usage.get("output_token_details", {}) if usage else {}
    billed = details.get("reasoning")
    if billed is None or len(shown) == len(message.content):
        return message, 0
    return message.model_copy(update={"content": shown}), billed


def _count_history_tokens(messages: Iterable[MessageLikeRepresentation]) -> int:
    """Estimate what messages cost as history.

    Reasoning replays as an encrypted blob about 20 characters a token, so counted as text
    one thought read as 5 to 15 times its size and kept a run past the fold trigger. Never
    scaled by the reported usage, which covers the whole request, tools included.
    """
    counted = [_without_encrypted_reasoning(message) for message in messages]
    shown = count_tokens_approximately([message for message, _ in counted])
    return shown + sum(billed for _, billed in counted)


class WorkspaceArchivingSummarizationMiddleware(SummarizationMiddleware):
    """Archives conversation history to the user's workspace before summarizing.

    Drop-in replacement for the previous VFS-backed middleware. The archive
    path is injected into the summary message so the agent can fetch detail
    on demand via the read tool.
    """

    def __init__(
        self,
        model: BaseChatModel,
        *,
        trigger: ContextSize | TriggerClause | list[ContextSize | TriggerClause] | None = (
            "fraction",
            0.85,
        ),
        keep: ContextSize = ("messages", 15),
        archive: ArchiveReader | None = "read_tool",
        excluded_tools: set[str] | None = None,
        token_counter: TokenCounter = _count_history_tokens,
    ) -> None:
        super().__init__(
            model=model,
            trigger=trigger,
            keep=keep,
            token_counter=token_counter,
            summary_prompt=CONVERSATION_SUMMARY_PROMPT,
        )
        self.archive = archive
        self.excluded_tools = excluded_tools or set()

    @override
    async def abefore_model(
        self, state: AgentState[object], runtime: Runtime[None]
    ) -> dict[str, list[AnyMessage | RemoveMessage] | list[WorkRecord]] | None:
        """Fold the oldest turns into one summary before the model call, past the trigger."""
        model_at = runtime.model_at if isinstance(runtime, BigtoolRuntime) else None
        # Runtime carries no config (LangGraph's Runtime deliberately omits it); get_config() does.
        update: SummaryUpdate | None = await self.afold(state, get_config(), model_at)
        if update is None:
            return None
        return {"messages": update["messages"], "work_log": update["work_log"]}

    async def afold(
        self, state: AgentState[object], config: RunnableConfig, model_at: ModelAt | None = None
    ) -> SummaryUpdate | None:
        """Return the fold of state's oldest turns into one summary, or None under the trigger.

        model_at gives the run's own model, whose cached request the summary call extends;
        off a run, the middleware's model answers. The update is an in-place delta (summary
        takes the first folded id, the rest are removed), ahead of the kept tail.
        """
        if not self.should_fold(state):
            return None

        leading = [m for m in state["messages"] if slot_of(m) in LEADING_SLOTS]
        conversation = _conversation(state["messages"])
        gaia_state: GaiaAgentState = cast("GaiaAgentState", state)
        verbatim = frozenset(gaia_state.get("verbatim_message_ids") or ())
        cut = self._fitting_cut(leading, conversation, self._kept_tail_start(conversation))
        folded = _removable(_foldable(conversation, cut), verbatim)
        if not self._frees_enough(folded):
            return None

        # Ends on the last message it replaces: a request right after that is no part of it.
        last = next(index for index, m in enumerate(conversation) if m is folded[-1])
        past = conversation[: last + 1]
        thread = [*leading, *past]
        # Steps toward the request the whole thread is on, which may sit past the fold.
        request = _running_request(conversation)
        has_progress = bool(request) and request.start < len(past)
        ask = _summary_request(past, folded, has_progress=has_progress)
        summary_text = await self._asummarize(
            [*thread, HumanMessage(content=ask)],
            model_at(thread) if model_at else self.model,
            config,
        )
        if summary_text is None:
            return None
        summary_message = self._build_new_messages(summary_text)[0]
        summary_message.id = folded[0].id
        if self.archive is not None:
            archive_path = await self._archive_or_none(state, config)
            if archive_path:
                _inject_archive_path(summary_message, archive_path, self.archive)
        # The plan's last statement may be among the folded turns; the summary restates it.
        work_list = format_work_list(gaia_state.get("todos") or [])
        if work_list and isinstance(summary_message.content, str):
            summary_message.content += f"\n\n{work_list}"
        return SummaryUpdate(
            messages=[
                summary_message,
                *(RemoveMessage(id=cast("str", m.id)) for m in folded[1:]),
            ],
            work_log=record_folded_work(conversation, folded, gaia_state.get("work_log") or []),
        )

    def _frees_enough(self, folded: list[AnyMessage]) -> bool:
        """Return whether folding these frees at least what a fold keeps word for word.

        A smaller fold leaves history near the trigger, so the next call would fold again:
        one large result holds the kept tail until newer steps outgrow it.
        """
        new = _new_history(folded)
        kind, kept = self.keep
        return bool(new) and (kind != "tokens" or self.token_counter(new) >= kept)

    def _fitting_cut(
        self, leading: list[AnyMessage], conversation: list[AnyMessage], cut: int
    ) -> int:
        """Return the latest place up to cut where the summary request still fits the model's input.

        Only before a non-tool message, so a call and its results stay together; what is
        left folds on a later pass.
        """
        limit = self._get_profile_limits()
        if limit is None:
            return cut
        budget = int(limit * SUMMARY_INPUT_BUDGET_FRACTION)
        used = self.token_counter([*leading, HumanMessage(content=CONVERSATION_SUMMARY_PROMPT)])
        # Equivalent under mutation: a conversation never opens on a tool result, so its first
        # message sets this before it is read.
        fitting = 0  # pragma: no mutate
        for index, message in enumerate(conversation[:cut]):
            if not isinstance(message, ToolMessage):
                fitting = index
            used += self.token_counter([message])
            if used > budget:
                break
        else:
            return cut
        if not _new_history(_foldable(conversation, fitting)):
            log.error(
                f"{LogTag.AGENT} Summary input over the model's budget",
                message_count=len(_foldable(conversation, cut)),
                budget_tokens=budget,
            )
        return fitting

    async def _asummarize(
        self, request: list[AnyMessage], model: ModelRunnable, config: RunnableConfig
    ) -> str | None:
        """Return model's summary, or None when history must stay.

        LangChain's _acreate_summary trims the input to 4000 tokens, which dropped the
        previous summary, and returns a failure as text that would replace the history.
        """
        try:
            # One attempt: a failed fold is tried again before the next call.
            response = cast(
                "AIMessage",
                await ainvoke_llm(
                    model,
                    request,
                    config=merge_configs(config, SILENT_LLM_CONFIG, _SUMMARY_METADATA),
                    label=FOLD_LABEL,
                    options=LLMInvokeOptions(max_attempts=1),
                ),
            )
        except Exception as e:
            log.error(
                f"{LogTag.AGENT} Summary generation failed",
                error_type=type(e).__name__,
                message_count=len(request) - 1,
            )
            return None
        text = response.text.strip()
        if not text:
            log.error(f"{LogTag.AGENT} Summary generation failed", error_type="EmptySummary")
            return None
        return text

    async def _archive_or_none(
        self, state: AgentState[object], config: RunnableConfig
    ) -> str | None:
        """Archive the full history; a failed archive is reported and never blocks the summary."""
        try:
            return await self._archive(state, config)
        except JuiceFSUnavailable as e:
            log.warning(
                f"{LogTag.AGENT} Archive skipped (workspace unavailable)",
                error_type=type(e).__name__,
            )
        except Exception as e:
            log.error(f"{LogTag.AGENT} Archive failed", error_type=type(e).__name__)
        return None

    @override
    def _get_profile_limits(self) -> int | None:
        """Return the model's window, capped at the price tier of the model the current run calls.

        The model here is the graph's: its profile cannot know which model a run's lane picked.
        """
        window = super()._get_profile_limits()
        if window is None:
            return None
        return run_input_window(window, agent_configurable(ensure_config()))

    def should_fold(self, state: AgentState[object]) -> bool:
        """Return whether the history a fold can remove has passed the trigger.

        Never counts the leading slots or the running request: no fold removes them, so
        counting them refolds a run on every call once they alone near the trigger.
        """
        counted = [
            m
            for m in _history(_conversation(state.get("messages", [])))
            if not (isinstance(m, ToolMessage) and getattr(m, "name", None) in self.excluded_tools)
        ]
        return self._should_summarize(counted, self.token_counter(counted))

    @override
    def _should_summarize_based_on_reported_tokens(
        self, messages: list[AnyMessage], threshold: float
    ) -> bool:
        """Never fold on the provider's usage: it counts the prompt and tool schemas no fold removes."""
        del messages, threshold
        return False

    def _kept_tail_start(self, conversation: list[AnyMessage]) -> int:
        """Return where the verbatim tail starts in conversation, sized on the foldable history alone."""
        history = _history(conversation)
        cut = self._determine_cutoff_index(history)
        if cut == len(history):
            return len(conversation)
        return next(index for index, m in enumerate(conversation) if m is history[cut])

    async def _archive(self, state: AgentState[object], config: RunnableConfig) -> str:
        messages = [m for m in state.get("messages", []) if not is_gaia_authored_note(m)]
        configurable: AgentConfigurable = agent_configurable(config)
        user_id = configurable.get("user_id")
        thread_id = configurable.get("thread_id")
        conversation_id = configurable.get("vfs_session_id") or thread_id
        if not user_id:
            raise ValueError("archive requires 'user_id' in configurable")
        if not conversation_id:
            raise ValueError("archive requires 'vfs_session_id' or 'thread_id' in configurable")

        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        # The fold id keeps two folds within one second from overwriting the older archive.
        relative_path = f"archives/pre_summary_{timestamp}_{uuid4().hex[:8]}.json"
        history = self._serialize_messages(messages)

        _, sandbox_path = await write_session_file(
            user_id=user_id,
            conversation_id=conversation_id,
            relative_path=relative_path,
            content=json.dumps(history, indent=2, default=str),
        )
        log.info(
            f"{LogTag.AGENT} Archived messages before summarization",
            message_count=len(messages),
            sandbox_path=sandbox_path,
        )
        return sandbox_path

    def _serialize_messages(self, messages: list[AnyMessage]) -> list[ArchivedMessage]:
        history: list[ArchivedMessage] = []
        for msg in messages:
            # Text-extract so inline media never lands base64 in the archive —
            # the archive is a text record of the conversation, and a single
            # image block would add ~1.4 MB of base64 to the JSON.
            entry: ArchivedMessage = {
                "type": type(msg).__name__,
                "content": extract_text_content(msg.content)
                if hasattr(msg, "content")
                else str(msg),
            }
            tool_calls: list[ToolCall] = getattr(msg, "tool_calls", None) or []
            if tool_calls:
                entry["tool_calls"] = [
                    {"id": tc.get("id"), "name": tc.get("name"), "args": tc.get("args")}
                    for tc in tool_calls
                ]
            if isinstance(msg, ToolMessage):
                entry["tool_call_id"] = msg.tool_call_id
                entry["name"] = getattr(msg, "name", None)
            history.append(entry)
        return history


def _inject_archive_path(
    summary_message: HumanMessage, archive_path: str, reader: ArchiveReader
) -> None:
    """Annotate the summary message with the archive path and how to read it."""
    if isinstance(summary_message.content, str):
        summary_message.content += (
            f"\n\n[Full history archived at: {archive_path}. {_ARCHIVE_HINTS[reader]}]"
        )
    summary_message.additional_kwargs["archive_path"] = archive_path


def _opening(message: AnyMessage) -> str:
    """Return the words a message opens with, on one line."""
    return " ".join(extract_text_content(message.content).split())[:_OPENING_CHARS]


def _summary_request(
    past: list[AnyMessage], folded: list[AnyMessage], *, has_progress: bool
) -> str:
    """Ask for the record that replaces folded, naming what of past stays beside it."""
    kept = [m for m in past if m not in folded and not is_gaia_authored_note(m)]
    openings = "\n".join(f'- "{opening}"' for m in kept if (opening := _opening(m)))
    return CONVERSATION_SUMMARY_PROMPT.format(
        kept=_KEPT_MESSAGES.format(openings=openings) if openings else "",
        progress=_PROGRESS if has_progress else "",
    )


def _foldable(conversation: list[AnyMessage], cut: int) -> list[AnyMessage]:
    """Return what sits before cut less the running request and the notes opening it, which never fold."""
    request = _running_request(conversation)
    return [m for index, m in enumerate(conversation[:cut]) if index not in request]


def _new_history(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Return messages less an old summary and GAIA's notes, which free nothing by being folded again."""
    return [m for m in messages if not (is_conversation_summary(m) or is_gaia_authored_note(m))]


def _conversation(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Return the thread less its leading prompt slots, which no fold touches."""
    return [m for m in messages if slot_of(m) not in LEADING_SLOTS]


def _running_request(conversation: list[AnyMessage]) -> range:
    """Return the indices of the running turn's request and the notes around it; empty when none.

    Its recall block opens it and its clock closes it: together they are what the run's
    first request ended with, so a fold after them is read back from the prompt cache.
    """
    start = running_turn_start(conversation)
    if start is None:
        return range(0)
    opening, end = start, start + 1
    while opening > 0 and is_gaia_authored_note(conversation[opening - 1]):
        opening -= 1
    while end < len(conversation) and is_gaia_authored_note(conversation[end]):
        end += 1
    return range(opening, end)


def _history(conversation: list[AnyMessage]) -> list[AnyMessage]:
    """Return what folds can remove: the conversation less the running request (the brief)."""
    request = _running_request(conversation)
    return [m for index, m in enumerate(conversation) if index not in request]


def _removable(prefix: list[AnyMessage], verbatim: frozenset[str]) -> list[AnyMessage]:
    """Return the prefix messages a RemoveMessage can target, keeping tool pairs whole.

    The verbatim ids stay word for word, and so do id-less messages (threads written
    before out-of-band writes carried ids). A kept message keeps its tool pair, or the
    provider would get a tool result with no call, or a call with no result.
    """
    kept = [m for m in prefix if m.id is None or m.id in verbatim]
    kept_results = {m.tool_call_id for m in kept if isinstance(m, ToolMessage)}
    kept_calls: set[str | None] = set()
    for m in kept:
        if isinstance(m, AIMessage):
            kept_ai_calls: list[ToolCall] = m.tool_calls
            kept_calls |= {tc["id"] for tc in kept_ai_calls}
    removable: list[AnyMessage] = []
    for m in prefix:
        if m in kept:
            continue
        if isinstance(m, AIMessage):
            tool_calls: list[ToolCall] = m.tool_calls
            if {tc["id"] for tc in tool_calls} & kept_results:
                continue
        if isinstance(m, ToolMessage) and m.tool_call_id in kept_calls:
            continue
        removable.append(m)
    return removable
