"""Workspace-archiving summarization middleware.

Summarizes only the conversation (never GAIA's prompt slots), and archives the
full message history to the persistent workspace first. The agent can recover
any detail from /workspace/sessions/{conv}/archives/... — with its own read tool,
or, for a tier that has none, by asking the executor to read it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial
import json
from typing import Literal, NamedTuple, TypedDict, cast, override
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
    RemoveMessage,
    ToolCall,
    ToolMessage,
    get_buffer_string,
)
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.runnables import RunnableConfig, ensure_config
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
from app.agents.llm.client import SILENT_LLM_CONFIG, with_llm_retry
from app.agents.llm.lane import run_input_window
from app.agents.llm.multimodal import extract_text_content
from app.agents.middleware.runtime_adapter import GaiaAgentState
from app.agents.tools.todo_tools import format_work_list
from app.constants.log_tags import LogTag
from app.constants.summarization import SUMMARY_INPUT_BUDGET_FRACTION
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.services.storage import JuiceFSUnavailable, write_session_file
from shared.py.wide_events import log

# The {messages} placeholder is filled with the folded messages (XML): older
# conversation in <messages>, then, when a long run folds its own finished steps,
# those steps in <progress>. The request being worked on is never folded.
CONVERSATION_SUMMARY_PROMPT = """You are condensing part of a conversation between a user and GAIA, their personal assistant, so it fits in memory. What you write replaces the messages below, so anything you leave out is gone.

<messages> holds older conversation. If it opens with an earlier summary, that summary is part of the record: carry every fact and identifier in it forward into yours, merged with what came after, unless a later message corrects it.
<progress>, when present, holds steps GAIA already took toward the request it is working on right now. That request stays in the conversation word for word after your summary; only these steps are being folded.

Write a factual record:
- Each thing the user asked, and whether GAIA finished it. A request GAIA answered is finished: record it as done, with the substance of the answer (the names, numbers, subjects and dates it reported).
- What the user told GAIA about themselves, their plans and preferences: names, people, dates, places, numbers, decisions.
- What GAIA did and found: the tools it used and what they returned, stated as findings. Do not copy message bodies, logs or long result text.
- Every identifier needed to find something again, exactly as written: message, thread, event and record ids, ticket and PR numbers, links, file paths, account names.
- When <progress> is present, end with a line "Progress on the current request:" followed by each step already done and what it returned, with its identifiers, stated as done. Record what is still missing as a fact ("not fetched yet: ..."), never as an instruction.
- Anything explicitly left unresolved in an older request, stated as a fact ("not done yet: ...").

Rules:
- Past tense, plain statements. No goals, plans, advice or instructions to anyone.
- Never record a request as unfinished when GAIA delivered an answer to it.
- Leave out GAIA's own operating rules, formatting conventions and persona. Only what happened in the conversation.
- Keep specifics exact. Drop small talk and repetition.
- Write it the way a sharp person takes notes: short, direct sentences or a flat list, plain words, no filler.

Reply with the summary only.

{messages}"""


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


# LangChain's default scales by the provider's reported usage, which covers the whole
# request (prompt slots, tool schemas), so a count of the history alone would balloon.
_count_text_tokens: TokenCounter = partial(
    count_tokens_approximately, use_usage_metadata_scaling=False
)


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
        token_counter: TokenCounter = _count_text_tokens,
    ) -> None:
        # The summary call runs inside the graph, so without the silent flag
        # LangGraph's messages stream hands its tokens to the chat as the reply.
        # The binding forwards .profile/._llm_type/._get_ls_params to the model.
        silent_model = cast("BaseChatModel", model.with_config(SILENT_LLM_CONFIG))
        super().__init__(
            model=silent_model,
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
        # Runtime carries no config (LangGraph's Runtime deliberately omits it); get_config() does.
        del runtime
        update: SummaryUpdate | None = await self.afold(state, get_config())
        if update is None:
            return None
        return {"messages": update["messages"], "work_log": update["work_log"]}

    async def afold(
        self, state: AgentState[object], config: RunnableConfig
    ) -> SummaryUpdate | None:
        """Return the fold of state's oldest turns into one summary, or None under the trigger.

        The leading slots are never touched; a folded turn's notes (recall, clock, presence)
        go with it, unsummarized. The update is an in-place delta (summary takes the first
        folded id, the rest are removed) so the checkpoint keeps it ahead of the kept tail.
        """
        if not self.should_fold(state):
            return None

        conversation = _conversation(state["messages"])
        fold = _foldable(conversation, self._kept_tail_start(conversation))
        gaia_state: GaiaAgentState = cast("GaiaAgentState", state)
        verbatim = frozenset(gaia_state.get("verbatim_message_ids") or ())
        summarized = self._fitting_prefix(_removable([*fold.older, *fold.progress], verbatim))
        if not summarized:
            return None

        # Notes (presence, recall, clock) are folded away with the history but never
        # summarized: a stale line restated as summary text would read as current.
        to_summarize = [m for m in summarized if not is_gaia_authored_note(m)]
        if not to_summarize:
            return None

        progress_ids = {m.id for m in fold.progress}
        summary_text = await self._asummarize(
            _FoldedMessages(
                older=[m for m in to_summarize if m.id not in progress_ids],
                progress=[m for m in to_summarize if m.id in progress_ids],
            )
        )
        if summary_text is None:
            return None
        summary_message = self._build_new_messages(summary_text)[0]
        summary_message.id = summarized[0].id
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
                *(RemoveMessage(id=cast("str", m.id)) for m in summarized[1:]),
            ],
            work_log=record_folded_work(conversation, summarized, gaia_state.get("work_log") or []),
        )

    def _fitting_prefix(self, messages: list[AnyMessage]) -> list[AnyMessage]:
        """Return the longest leading run whose summary prompt fits the summary model's input.

        Measured on the XML the prompt is sent as, which is longer than the raw
        messages the trigger counts. Cut only before a non-tool message, so a call
        and its results stay together; what is left folds on a later pass.
        """
        limit = self._get_profile_limits()
        if limit is None or not messages:
            return messages
        budget = int(limit * SUMMARY_INPUT_BUDGET_FRACTION) - self._prompt_tokens(
            self.summary_prompt.format(messages="")
        )
        used = 0
        # Equivalent under mutation: a prefix never opens on a ToolMessage (_removable
        # keeps pairs whole), so index 0 always sets this before it is read.
        safe_end = 0  # pragma: no mutate
        for index, message in enumerate(messages):
            if not isinstance(message, ToolMessage):
                safe_end = index
            used += self._prompt_tokens(get_buffer_string([message], format="xml"))
            if used > budget:
                fitting = messages[:safe_end]
                break
        else:
            return messages
        if all(is_conversation_summary(m) for m in fitting):
            # Nothing past the old summary fits: folding it alone frees no context.
            log.error(
                f"{LogTag.AGENT} Summary input over the model's budget",
                message_count=len(messages),
                budget_tokens=budget,
            )
            return []
        return fitting

    def _prompt_tokens(self, text: str) -> int:
        """Estimate prompt text with the middleware's own counter."""
        return self.token_counter([HumanMessage(content=text)])

    async def _asummarize(self, folded: _FoldedMessages) -> str | None:
        """Return the summary of the whole prefix, or None when history must stay.

        Never trimmed: LangChain's 4000-token trim dropped the previous summary
        and emptied behind one large tool result. Its _acreate_summary also turns
        a failure into "Error generating summary" text that would replace the prefix.
        """
        prompt = self.summary_prompt.format(messages=_render_folded(folded))
        try:
            # One attempt, as before; the wrapper adds the stream stall deadlines.
            response = cast(
                "AIMessage",
                await with_llm_retry(self.model, max_attempts=1).ainvoke(
                    prompt, config={"metadata": {"lc_source": SUMMARY_SOURCE}}
                ),
            )
        except Exception as e:
            log.error(
                f"{LogTag.AGENT} Summary generation failed",
                error_type=type(e).__name__,
                message_count=len(folded.older) + len(folded.progress),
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


class _FoldedMessages(NamedTuple):
    """What one fold summarizes: older conversation, and the running request's finished steps."""

    older: list[AnyMessage]
    progress: list[AnyMessage]


def _render_folded(folded: _FoldedMessages) -> str:
    """Render the summarizer's input: older conversation, then the running request's steps apart.

    The steps are labelled so the summary records them as done toward the request
    still in context, rather than as an old request left unfinished.
    """
    rendered = f"<messages>\n{get_buffer_string(folded.older, format='xml')}\n</messages>"
    if folded.progress:
        steps = get_buffer_string(folded.progress, format="xml")
        rendered += f"\n\n<progress>\n{steps}\n</progress>"
    return rendered


def _foldable(conversation: list[AnyMessage], cutoff: int) -> _FoldedMessages:
    """Return what to fold: history before the running turn, else that turn's finished steps.

    Never the running turn's request nor the notes opening it (its recall block).
    With only an old summary or notes before it (a long executor run), its finished
    tool steps fold instead; cutoff is already a safe tool-pair boundary.
    """
    request = _running_request(conversation)
    if not request:
        return _FoldedMessages(older=conversation[:cutoff], progress=[])
    opening, start = request.start, request.stop - 1
    before = conversation[: min(opening, cutoff)]
    if any(not (is_conversation_summary(m) or is_gaia_authored_note(m)) for m in before):
        return _FoldedMessages(older=before, progress=[])
    steps = conversation[start + 1 : cutoff]
    # Nothing new to fold: re-summarizing the old summary alone frees no context.
    if not steps:
        return _FoldedMessages(older=[], progress=[])
    return _FoldedMessages(older=before, progress=steps)


def _conversation(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Return the thread less its leading prompt slots, which no fold touches."""
    return [m for m in messages if slot_of(m) not in LEADING_SLOTS]


def _running_request(conversation: list[AnyMessage]) -> range:
    """Return the indices of the running turn's request and the notes opening it; empty when none."""
    start = running_turn_start(conversation)
    if start is None:
        return range(0)
    opening = start
    while opening > 0 and is_gaia_authored_note(conversation[opening - 1]):
        opening -= 1
    return range(opening, start + 1)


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
