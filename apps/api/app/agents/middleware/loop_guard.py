"""Tool-loop guardrail middleware.

Tracks identical failures (same tool + args failing, by status or by an error body),
same-tool failures, and repeats (the same tool + args issued again this run,
whatever the outcome). A read-only call repeated after a fold took its result out
of the thread, or repeated past the repeat block, is answered from the run's own
record instead of being run again or refused. Warn thresholds append an in-band note; stop thresholds skip the call with
a synthetic error (failure stops in background runs only). A warned or blocked
result is stamped with its StallSignal for the run's telemetry, a call and result
both new to the run with LOOP_GUARD_PROGRESS_KWARG for its progress count.

Counters are keyed by run (thread_id + root_request_id): the graph is a
per-process singleton, and the executor keeps one thread per conversation
across every turn and scheduled run. A bounded LRU keeps memory flat.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypedDict, cast, override

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.types import Command

from app.agents.context.slots import APP_GUIDE_MARKER
from app.agents.core.outcome_review import SavedResult, earlier_result, effective_call
from app.agents.core.run_progress import StallSignal, call_key
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.llm.multimodal import extract_text_content
from app.agents.middleware.compaction import as_tool_message_command
from app.agents.tools.coding._context import canonical_rel
from app.agents.tools.execute.effect import tool_effect
from app.agents.tools.execute.resolver import ResolvedTool, find_tool
from app.agents.tools.execute.unwrap import unwrap_execute_call
from app.constants.agents import TOOL_RESULT_NOTE_SEPARATOR
from app.constants.llm import (
    LOOP_GUARD_ACTIVATION_REUSED_NOTE,
    LOOP_GUARD_FRESH_READS,
    LOOP_GUARD_MAX_TRACKED_RUNS,
    LOOP_GUARD_POINTER_KWARG,
    LOOP_GUARD_PROGRESS_KWARG,
    LOOP_GUARD_REUSE_REPEAT,
    LOOP_GUARD_REUSED_NOTE,
    LOOP_GUARD_SAME_RESULT_SIGNAL,
    LOOP_GUARD_SIGNAL_KWARG,
    LOOP_GUARD_STOP_IDENTICAL,
    LOOP_GUARD_STOP_REPEAT,
    LOOP_GUARD_STOP_SAME_TOOL,
    LOOP_GUARD_UNCHANGED_NOTE,
    LOOP_GUARD_WARN_IDENTICAL,
    LOOP_GUARD_WARN_REPEAT,
    LOOP_GUARD_WARN_SAME_TOOL,
)
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable, runtime_configurable
from app.models.execute_models import ToolEffect
from app.override.langgraph_bigtool.utils import State
from app.services.hil.utils import GatedCall, raw_tool_call, unpack_tool_call
from app.services.storage import resolve_user_file
from shared.py.wide_events import log

_UNKNOWN_RUN = "unknown"

# Tools that can change a workspace file a read already returned; any of them
# since the saved read invalidates an unchanged stub.
_WORKSPACE_WRITE_TOOLS = frozenset(
    {"write", "edit", "bash", "execute", "spawn_subagent", "download"}
)

# Account tools that can change what an activation reply would say; a repeat
# activation is reused unless one of these ran since.
_ACTIVATION_INVALIDATING_TOOLS = frozenset({"connect_integration", "disconnect_integration"})

#: (thread_id, root_request_id): one run of one graph thread.
RunKey = tuple[str, str]


class _ReadArgs(TypedDict, total=False):
    """The read tool arguments the fingerprint checks."""

    path: object


class _LoopMessagesState(TypedDict, total=False):
    """Subset of agent state read when checking live APP_GUIDE messages."""

    messages: Sequence[AnyMessage]


class _ActivationArtifact(TypedDict, total=False):
    """The ActivationRecord a loaded integration's reply carries."""

    activated_integration: object


def _stamp(result: ToolMessage, signal: StallSignal) -> None:
    result.additional_kwargs = {**result.additional_kwargs, LOOP_GUARD_SIGNAL_KWARG: signal.value}


class _RunCounters:
    """Call and failure tallies for a single run."""

    __slots__ = (
        "calls",
        "identical",
        "last_failure_key",
        "per_tool",
        "read_fingerprints",
        "results",
    )

    def __init__(self) -> None:
        # (tool_name, args_hash) -> consecutive identical-argument failures
        self.identical: dict[tuple[str, str], int] = {}
        # The most recent failing (tool_name, args_hash), or None after a success.
        # Used to keep `identical` truly consecutive: any intervening success or a
        # different failing call breaks the streak.
        self.last_failure_key: tuple[str, str] | None = None
        # tool_name -> total failures for this tool this run
        self.per_tool: dict[str, int] = {}
        # (tool_name, args_hash) -> times issued this run, whatever the outcome,
        # consecutive or not: interleaving reset a consecutive-only count while a
        # live run issued one query 14 times.
        self.calls: dict[tuple[str, str], int] = {}
        # (tool_name, result hash) -> times that successful result came back this run.
        self.results: dict[tuple[str, str], int] = {}
        # read args hash -> (mtime_ns, size) of the file when this run last read it
        # successfully; a fingerprint mismatch (own or a child's write) bars the stub.
        self.read_fingerprints: dict[str, tuple[int, int]] = {}


class LoopGuardMiddleware(AgentMiddleware):
    """Nudge a model looping on a tool call, then halt it; stamp the calls that make progress.

    Failure stops are decided per call from the run's execution_mode: the
    executor graph is one per-process singleton shared by both run kinds.
    """

    def __init__(self, max_tracked_runs: int = LOOP_GUARD_MAX_TRACKED_RUNS) -> None:
        super().__init__()
        self._max_tracked_runs = max_tracked_runs
        self._runs: OrderedDict[RunKey, _RunCounters] = OrderedDict()

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]],
    ) -> ToolMessage | Command[str]:
        call = raw_tool_call(request)
        tool_name, tool_call_id = call.name, call.id
        args_key = call_key(call.args)
        failure_key = (tool_name, args_key)

        configurable: AgentConfigurable = runtime_configurable(request)
        counters = self._counters_for(self._run_key(configurable))
        # Only carry the identical tally when the immediately-preceding failure was
        # this same call — a success or a different failing call in between resets
        # the "consecutive" streak.
        identical_before = (
            counters.identical.get(failure_key, 0)
            if counters.last_failure_key == failure_key
            else 0
        )
        same_tool_before = counters.per_tool.get(tool_name, 0)

        # Identical calls this run, regardless of outcome (redundant duplicates).
        repeat = counters.calls.get(failure_key, 0) + 1
        counters.calls[failure_key] = repeat

        if (
            reused := await self._reused_read(request, configurable, repeat, counters, args_key)
        ) is not None:
            # A saved success breaks the consecutive failure streak as a real one does.
            counters.last_failure_key = None
            return reused

        # Only a background run has no user to be surprised by a refused call.
        if configurable.get("execution_mode") == "background":
            # Failure-specific stop is checked FIRST: it's the more specific
            # diagnosis, and checking repeat first would shadow it with the
            # generic duplicate message on a run of identical failing calls.
            stopped = self._hard_stop_message(
                tool_name, tool_call_id, identical_before, same_tool_before
            )
            if stopped is not None:
                log.warning(
                    f"{LogTag.AGENT} Loop guard hard-stopped tool — tool not executed",
                    tool_name=tool_name,
                    identical=identical_before,
                    same_tool=same_tool_before,
                )
                return stopped

        # A repeat returns what the run already has, so it is refused whoever is watching.
        if repeat >= LOOP_GUARD_STOP_REPEAT:
            log.warning(
                f"{LogTag.AGENT} Loop guard hard-stopped tool — redundant duplicate call not executed",
                tool_name=tool_name,
                repeat=repeat,
            )
            return ToolMessage(
                content=(
                    f"[Loop guard] Blocked without executing: `{tool_name}` has already been "
                    f"called {repeat} times this run with identical arguments (limit "
                    f"{LOOP_GUARD_STOP_REPEAT}). Re-running it will return the same result — "
                    "reuse the earlier result, or if the task is done, stop and report it."
                ),
                tool_call_id=tool_call_id,
                name=tool_name,
                status="error",
                additional_kwargs={
                    "loop_guard_stopped": True,
                    LOOP_GUARD_SIGNAL_KWARG: StallSignal.IDENTICAL_REPEAT.value,
                },
            )

        fingerprint_before = (
            await self._read_fingerprint(configurable, cast(_ReadArgs, call.args))
            if tool_name == "read"
            else None
        )
        result = await handler(request)
        # Only failures feed the loop counters; a success breaks the consecutive
        # streak (clears last_failure_key) so an alternating fail/succeed pattern
        # never trips the identical guard.
        if not isinstance(result, ToolMessage) or not tool_call_failed(result):
            counters.last_failure_key = None
            # spawn_subagent and other state-writing tools answer with a Command around their message.
            matched = as_tool_message_command(result)
            message = matched[1] if matched is not None else result
            if isinstance(message, ToolMessage):
                self._note_result(counters, tool_name, message, first_call=repeat == 1)
                if fingerprint_before is not None:
                    counters.read_fingerprints[args_key] = fingerprint_before
            # A successful call that repeats identical arguments is still a loop —
            # warn in-band so the model reuses the earlier result instead of
            # re-issuing the same handoff/search.
            if isinstance(result, ToolMessage) and repeat >= LOOP_GUARD_WARN_REPEAT:
                log.warning(
                    f"{LogTag.AGENT} Loop guard repeat-warning appended for tool",
                    tool_name=tool_name,
                    repeat=repeat,
                )
                self._append_note(
                    result,
                    f"{TOOL_RESULT_NOTE_SEPARATOR}[Loop guard: `{tool_name}` has now been called "
                    f"{repeat} times this run "
                    "with identical arguments. The result won't change — reuse the earlier result "
                    "and move on instead of repeating this call.]",
                )
                _stamp(result, StallSignal.IDENTICAL_REPEAT)
            return result

        identical = identical_before + 1
        same_tool = same_tool_before + 1
        counters.identical[failure_key] = identical
        counters.last_failure_key = failure_key
        counters.per_tool[tool_name] = same_tool

        warning = self._warning_note(tool_name, identical, same_tool)
        if warning:
            log.warning(
                f"{LogTag.AGENT} Loop guard warning appended",
                tool_name=tool_name,
                identical=identical,
                same_tool=same_tool,
            )
            note, signal = warning
            self._append_note(result, note)
            _stamp(result, signal)
        return result

    async def _reused_retrieval(
        self,
        request: ToolCallRequest,
        configurable: AgentConfigurable,
        repeat: int,
        call: GatedCall,
        raw: GatedCall,
    ) -> ToolMessage | None:
        # Retrieval results are not work evidence, so earlier_result never holds
        # them; a repeat reuses the pointer unless a non-readonly call intervened.
        if repeat < LOOP_GUARD_REUSE_REPEAT:
            return None
        retrieved = self._earlier_live_result(cast(State, request.state or {}), raw)
        if retrieved is None:
            return None
        reads = await find_tool(configurable.get("user_id"), call.name)
        if not await _reads_what_the_run_cannot_change(reads):
            return None
        for later in retrieved.later_tools - {call.name}:
            written = await find_tool(configurable.get("user_id"), later)
            if not await _reads_what_the_run_cannot_change(written):
                return None
        log.info(f"{LogTag.AGENT} Loop guard answered a repeated retrieval with a stub")
        log.set_ns("loop_guard", reused_reads=1)
        return self._pointer_stub(raw)

    async def _reused_activation(
        self, request: ToolCallRequest, repeat: int, raw: GatedCall
    ) -> ToolMessage | None:
        # Activation is idempotent; a repeat reuses the pointer unless an account
        # tool ran since (which can change what the activation reply says).
        if repeat < LOOP_GUARD_REUSE_REPEAT:
            return None
        saved = earlier_result(cast(State, request.state or {}), raw.name, raw.args)
        if saved is None or saved.later_tools & _ACTIVATION_INVALIDATING_TOOLS:
            return None
        # Only a reply that loaded the integration (carries an ActivationRecord) is
        # reusable: a connect prompt must reload once the user connects the account.
        artifact: _ActivationArtifact | None = (
            cast(_ActivationArtifact, saved.artifact) if isinstance(saved.artifact, dict) else None
        )
        if artifact is None:
            return None
        activated_id = artifact.get("activated_integration")
        if not isinstance(activated_id, str):
            return None
        if saved.folded:
            # Mid-run activations lose their notes/schemas when folded; only reuse
            # the stub when the integration's APP_GUIDE still sits in live context.
            state: _LoopMessagesState | None = (
                cast(_LoopMessagesState, request.state) if isinstance(request.state, dict) else None
            )
            messages = state.get("messages") or [] if state is not None else []
            has_guide = any(
                m.additional_kwargs.get(APP_GUIDE_MARKER) == activated_id for m in messages
            )
            if not has_guide:
                return None
            log.info(f"{LogTag.AGENT} Loop guard answered a repeated activation with a stub")
            log.set_ns("loop_guard", reused_reads=1)
            return ToolMessage(
                content=LOOP_GUARD_ACTIVATION_REUSED_NOTE,
                tool_call_id=raw.id,
                name=raw.name,
                additional_kwargs={
                    LOOP_GUARD_SIGNAL_KWARG: StallSignal.IDENTICAL_REPEAT.value,
                    LOOP_GUARD_POINTER_KWARG: True,
                },
            )
        log.info(f"{LogTag.AGENT} Loop guard answered a repeated activation with a stub")
        log.set_ns("loop_guard", reused_reads=1)
        return self._pointer_stub(raw)

    @staticmethod
    def _earlier_live_result(state: State, raw: GatedCall) -> SavedResult | None:
        """Return the latest identical result still in the thread, and what ran after it."""
        messages = state.get("messages") or []
        wanted_name, wanted_args = unwrap_execute_call(raw.name, raw.args)
        wanted_key = call_key(wanted_args)
        for index in range(len(messages) - 1, -1, -1):  # pragma: no mutate
            message = messages[index]
            if not isinstance(message, AIMessage):
                continue
            match = next(
                (
                    c
                    for c in message.tool_calls
                    if effective_call(c)[0] == wanted_name
                    and call_key(effective_call(c)[1]) == wanted_key
                ),
                None,
            )
            if match is None:
                continue
            match_id = next(v for k, v in match.items() if k == "id")
            # The executor passes the current AIMessage in the request state: skip
            # the pending call itself and keep looking for an earlier answered one.
            if match_id == raw.id:
                continue
            result = next(
                (
                    m
                    for m in messages[index + 1 :]
                    if isinstance(m, ToolMessage) and m.tool_call_id == match_id
                ),
                None,
            )
            if result is None or result.status == "error":
                return None
            # A pointer stub carries no artifact; follow provenance to the loaded reply.
            if result.additional_kwargs.get(LOOP_GUARD_POINTER_KWARG) is True:
                continue
            later = frozenset(
                effective_call(c)[0]
                for m in messages[index + 1 :]  # pragma: no mutate
                if isinstance(m, AIMessage)
                for c in m.tool_calls
            )
            # Retrieval lookup only finds live thread results; folded ones re-retrieve.
            folded = False  # pragma: no mutate
            return SavedResult(extract_text_content(result.content), folded, later, result.artifact)
        return None

    @staticmethod
    def _pointer_stub(raw: GatedCall) -> ToolMessage:
        """Build the pointer answer for a repeat whose full result is still in context above."""
        return ToolMessage(
            content=LOOP_GUARD_UNCHANGED_NOTE,
            tool_call_id=raw.id,
            name=raw.name,
            additional_kwargs={
                LOOP_GUARD_SIGNAL_KWARG: StallSignal.IDENTICAL_REPEAT.value,
                LOOP_GUARD_POINTER_KWARG: True,
            },
        )

    async def _reused_workspace_read(
        self,
        request: ToolCallRequest,
        configurable: AgentConfigurable,
        repeat: int,
        counters: _RunCounters,
        args_key: str,
    ) -> ToolMessage | None:
        raw = raw_tool_call(request)
        saved = earlier_result(cast(State, request.state or {}), raw.name, raw.args)
        if saved is None:
            return None
        # Workspace reads are never answered from a saved result (files change
        # under the run). A repeat with no intervening write is answered from the
        # saved result, or a pointer stub when that result is still above.
        if repeat < LOOP_GUARD_REUSE_REPEAT or (saved.later_tools & _WORKSPACE_WRITE_TOOLS):
            return None
        # Parent tool history cannot see a spawned child's writes to the shared
        # workspace, so freshness is the file's own fingerprint: recorded at the
        # last successful read, rechecked now. No record or a moved file re-reads.
        recorded = counters.read_fingerprints.get(args_key)
        if (
            recorded is None
            or await self._read_fingerprint(configurable, cast(_ReadArgs, raw.args)) != recorded
        ):
            return None
        log.info(f"{LogTag.AGENT} Loop guard answered an unchanged read with a stub")
        log.set_ns("loop_guard", reused_reads=1)
        if saved.folded:
            return ToolMessage(
                content=f"{saved.result}{TOOL_RESULT_NOTE_SEPARATOR}{LOOP_GUARD_REUSED_NOTE}",
                tool_call_id=raw.id,
                name=raw.name,
                additional_kwargs={LOOP_GUARD_SIGNAL_KWARG: StallSignal.IDENTICAL_REPEAT.value},
            )
        return self._pointer_stub(raw)

    async def _reused_read(
        self,
        request: ToolCallRequest,
        configurable: AgentConfigurable,
        repeat: int,
        counters: _RunCounters,
        args_key: str,
    ) -> ToolMessage | None:
        """Answer a repeated read-only call from the result the run saved; None runs it as usual.

        Only a result a fold took out of the thread, or a repeat the guard would block:
        a read the model can still see may be checking something its own work changed.
        """
        call = unpack_tool_call(request)
        raw = raw_tool_call(request)
        saved = earlier_result(cast(State, request.state or {}), raw.name, raw.args)
        if raw.name == "retrieve_tools" and not (saved is not None and saved.folded):
            return await self._reused_retrieval(request, configurable, repeat, call, raw)
        if raw.name == "activate_integration":
            return await self._reused_activation(request, repeat, raw)
        if saved is None or (saved.folded and saved.has_media):
            return None
        if raw.name == "read":
            return await self._reused_workspace_read(
                request, configurable, repeat, counters, args_key
            )
        if not (saved.folded or repeat >= LOOP_GUARD_STOP_REPEAT):
            return None
        reads = await find_tool(configurable.get("user_id"), call.name)
        if not await _reads_what_the_run_cannot_change(reads):
            return None
        # A write since the saved read may have changed what it shows: read it again then.
        for later in saved.later_tools - {call.name}:
            written = await find_tool(configurable.get("user_id"), later)
            if not await _reads_what_the_run_cannot_change(written):
                return None
        log.info(f"{LogTag.AGENT} Loop guard answered a repeated read from the run's record")
        log.set_ns("loop_guard", reused_reads=1)
        return ToolMessage(
            content=f"{saved.result}{TOOL_RESULT_NOTE_SEPARATOR}{LOOP_GUARD_REUSED_NOTE}",
            tool_call_id=raw.id,
            name=raw.name,
            additional_kwargs={LOOP_GUARD_SIGNAL_KWARG: StallSignal.IDENTICAL_REPEAT.value},
        )

    @staticmethod
    async def _read_fingerprint(
        configurable: AgentConfigurable, args: _ReadArgs
    ) -> tuple[int, int] | None:
        """(mtime_ns, size) of the workspace file a read call targets; None when unresolvable."""
        path = args.get("path")
        user_id = configurable.get("user_id")
        if not isinstance(path, str) or not user_id:
            return None
        try:
            session_id = (
                configurable.get("vfs_session_id")
                or configurable.get("conversation_id")
                or configurable.get("thread_id")
            )
            _abs, rel = canonical_rel(path, session_id=session_id)
            target = await resolve_user_file(user_id, rel)
            stat = await asyncio.to_thread(target.stat)
        except Exception as exc:
            log.warning(
                f"{LogTag.AGENT} Could not fingerprint read file",
                error_type=type(exc).__name__,
            )
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def _hard_stop_message(
        self, tool_name: str, tool_call_id: str, identical: int, same_tool: int
    ) -> ToolMessage | None:
        """Return a synthetic error to send *instead of* running the tool, or None."""
        if identical >= LOOP_GUARD_STOP_IDENTICAL:
            signal = StallSignal.IDENTICAL_FAILURE
            content = (
                f"[Loop guard] Blocked without executing: `{tool_name}` has already failed "
                f"{identical} times this run with identical arguments (limit {LOOP_GUARD_STOP_IDENTICAL}). "
                "This call will keep failing — stop retrying it, re-read the earlier errors, and "
                "either change the arguments/approach or move on to a different step."
            )
        elif same_tool >= LOOP_GUARD_STOP_SAME_TOOL:
            signal = StallSignal.SAME_TOOL_FAILURE
            content = (
                f"[Loop guard] Blocked without executing: `{tool_name}` has already failed "
                f"{same_tool} times this run (limit {LOOP_GUARD_STOP_SAME_TOOL}). This tool is not "
                "working for the current task — stop calling it, re-read the earlier errors, and try "
                "a different approach or step."
            )
        else:
            return None
        return ToolMessage(
            content=content,
            tool_call_id=tool_call_id,
            name=tool_name,
            status="error",
            additional_kwargs={"loop_guard_stopped": True, LOOP_GUARD_SIGNAL_KWARG: signal.value},
        )

    def _warning_note(
        self, tool_name: str, identical: int, same_tool: int
    ) -> tuple[str, StallSignal] | None:
        """In-band note for an error result and the signal it names, or None below the thresholds."""
        if identical >= LOOP_GUARD_WARN_IDENTICAL:
            return (
                f"\n\n[Loop guard: this exact call to `{tool_name}` has now failed {identical} "
                "times in a row. Re-read the error above and change your arguments or approach — "
                "retrying it unchanged will keep failing.]"
            ), StallSignal.IDENTICAL_FAILURE
        if same_tool >= LOOP_GUARD_WARN_SAME_TOOL:
            return (
                f"\n\n[Loop guard: `{tool_name}` has failed {same_tool} times this run. Re-read the "
                "errors and reconsider your strategy instead of calling it again the same way.]"
            ), StallSignal.SAME_TOOL_FAILURE
        return None

    @staticmethod
    def _note_result(
        counters: _RunCounters, tool_name: str, result: ToolMessage, *, first_call: bool
    ) -> None:
        """Stamp a new call with a new result as progress; signal a new call that keeps getting an old one.

        A result the run already had, answering new arguments, is paging past the end.
        """
        result_key = (tool_name, call_key(result.text))
        copies = counters.results.get(result_key, 0) + 1
        counters.results[result_key] = copies
        if not first_call:
            return
        if copies == 1:
            result.additional_kwargs = {**result.additional_kwargs, LOOP_GUARD_PROGRESS_KWARG: True}
        elif copies >= LOOP_GUARD_SAME_RESULT_SIGNAL:
            _stamp(result, StallSignal.SAME_RESULT)

    @staticmethod
    def _append_note(result: ToolMessage, note: str) -> None:
        """Append the note to the error message's content in place.

        Tool errors from the DynamicToolNode carry string content; the list
        (content-block) form is handled defensively so the guard never drops a
        model's error text.
        """
        # Typed as `str | list[...]`, but kept as Any so the non-string, non-list
        # fallback below stays reachable rather than being narrowed away.
        content: Any = result.content
        if isinstance(content, str):
            result.content = content + note
        elif isinstance(content, list):
            result.content = [*content, note]
        else:
            result.content = f"{content}{note}"
        result.additional_kwargs = {
            **getattr(result, "additional_kwargs", {}),
            "loop_guard_warned": True,
        }

    def _counters_for(self, run_key: RunKey) -> _RunCounters:
        counters = self._runs.get(run_key)
        if counters is None:
            counters = _RunCounters()
            self._runs[run_key] = counters
            while len(self._runs) > self._max_tracked_runs:
                self._runs.popitem(last=False)
        else:
            self._runs.move_to_end(run_key)
        return counters

    @staticmethod
    def _run_key(configurable: AgentConfigurable) -> RunKey:
        return (
            configurable.get("thread_id") or _UNKNOWN_RUN,
            configurable.get("root_request_id") or _UNKNOWN_RUN,
        )


async def _reads_what_the_run_cannot_change(resolved: ResolvedTool | None) -> bool:
    """Return whether the tool only reads, and reads nothing the run itself changes.

    A tool the run cannot resolve is not one. The canonical name decides, so an alias
    cannot slip by.
    """
    return (
        resolved is not None
        and resolved.name not in LOOP_GUARD_FRESH_READS
        and await tool_effect(resolved) is ToolEffect.READ
    )
