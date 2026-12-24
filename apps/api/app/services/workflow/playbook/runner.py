"""Replay a playbook: run its recorded sequence for real, without a model driving it.

Each step is its own run of a real agent graph (create_agent) driven by ScriptedModel, since it
can read what the steps before it returned. A replay does not think: a model only fills the $ask
slots, right before the step they are in, and writes the result at the end.

A step with a when runs only when it holds, and one that reads a step that did not run does not
run either. A model that cannot tell (a when, a pick) stops the replay: the agent finishes the run.

A call lands on the trace as it completes, so a run that dies midway leaves a record and the agent
never repeats a side effect. A failed step only stops and reports; what follows is the worker's call.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
import json
from typing import Any, Literal, Protocol, TypeVar
from uuid import uuid4

from langchain_core.messages import ToolMessage
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.agents.core.background.run_stop import stop_requested
from app.agents.llm.client import ainvoke_structured, metered_config
from app.agents.middleware.factory import (
    AccountingOptions,
)
from app.agents.prompts.playbook_prompts import (
    PLAYBOOK_ASK_ELEMENT,
    PLAYBOOK_ASK_PROMPT,
    PLAYBOOK_NARRATION_FALLBACK_TEMPLATE,
    PLAYBOOK_NARRATION_PROMPT,
)
from app.agents.tools.core.registry import (
    UNKNOWN_TOOL_CATEGORY,
    ToolRegistry,
    get_tool_registry,
)
from app.agents.tools.execute.effect_claims import (
    StoredEffect,
    claimed_doc_create,
    doc_create_key,
    keep_doc_create,
)
from app.agents.tools.execute.unwrap import execute_call_note, unwrap_execute_call
from app.agents.workspace.offload import OffloadInfo, read_offload
from app.config.oauth_config import known_integrations
from app.constants.agents import PLAYBOOK_SUSPECT_BASELINE_WINDOW
from app.constants.execute import DOC_CREATE_TOOLS
from app.constants.hil import HIL_STATUS_KWARG
from app.constants.integrations import MANAGED_BY_COMPOSIO
from app.constants.log_tags import LogTag
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.agent_config import AgentConfigurableView
from app.models.agent_models import AgentConfigurable
from app.models.playbook_models import (
    PICK_CHOICE_FIELD,
    UNSURE,
    AskKind,
    AskSlot,
    ForEachStep,
    LocatedAsk,
    PickStep,
    PlaybookAskFill,
    PlaybookDocument,
    PlaybookStep,
    ToolStep,
    ask_slots,
    has_ask_slots,
)
from app.models.task_models import TaskRunDocument
from app.models.workflow_execution_models import (
    RecordedCall,
    RunMode,
    build_result_digest,
    carries_no_data,
    envelope_failure,
    largest_list_len,
    parse_result,
)
from app.services.workflow.playbook.evaluator import (
    NO_ITEM,
    AskAnswers,
    PlaceholderError,
    PlaybookUser,
    RunContext,
    StepResult,
    fill_ask_slots,
    last_run_index,
    resolve_args,
    resolve_value,
    steps_read,
)
from app.services.workflow.playbook.record import step_tool
from app.services.workflow.playbook.scripted_model import ScriptedCall, ScriptedModel
from app.services.workflow.playbook.tool_graph import run_tool_graph
from app.services.workflow.playbook.tool_space import ToolSpace, tool_space_denial
from app.utils.timezone import Timezone
from shared.py.wide_events import log

#: How much of a step's result the FAILURE REPORT quotes — a person reads
#: this, not the model. Kept separate from the narration bound: sharing one
#: bound once cut a JSON value mid-token and reported the run as truncated.
_FAILURE_QUOTE_MAX_CHARS = 120

#: How much of a step's result the NARRATION reads, separate from the
#: record's history bound — once truncated, it told the user it only saw
#: 3 of an inbox's 5 emails. Whole elements are shed, never half of one.
_NARRATION_RESULT_MAX_CHARS = 60_000
#: The arguments a step ran with, as the narration sees them. Seen live: told
#: only the tool name and 20 results, the verdict called a month of read mail
#: "unread, last 24 hours". The args are what it has to judge against.
_NARRATION_ARGS_MAX_CHARS = 400

#: What a replayed step's graph is metered and logged as.
_REPLAY_AGENT_NAME = "playbook_replay"

#: The labels a failure report gives the run's model calls.
_ASK_FILL_LABEL = "ask_fill"
_NARRATION_LABEL = "narration"

#: A replayed step is one tool call plus the turn that ends the loop. The ceiling
#: exists only so a tool whose result loops the graph cannot run away.
_REPLAY_RECURSION_LIMIT = 8

_YES_NO = {"yes": True, "no": False}

#: A completed line as a BRIEF quotes it back — the agent's fallback note and the
#: narration fallback the user reads. Both say what ran and roughly what came
#: back; neither needs the whole payload the narration itself was shown.
FALLBACK_LINE_MAX_CHARS = 1_500


class PlaybookNarration(BaseModel):
    """What the end-of-run call produces: the result and a verdict on the steps that ran."""

    result: str = Field(description="The run's user-facing result")

    @field_validator("result")
    @classmethod
    def _says_something(cls, value: str) -> str:
        # Seen live: a narration answered "..." and it was delivered as the run's
        # result. A result with no letter or digit in it is not one; refusing it
        # here makes the call raise, which stops the run and hands it to the agent.
        if not any(ch.isalnum() for ch in value):
            raise ValueError("the result says nothing")
        return value

    outcome: Literal["ok", "suspect"] = Field(
        default="ok",
        description="ok when the results plausibly fulfil the playbook, suspect otherwise",
    )
    reason: str = Field(default="", description="One line on why the run is suspect, else empty")


class PlaybookRunResult(BaseModel):
    """What a replay leaves behind, whether it finished or stopped partway."""

    ok: bool
    #: The user-facing result. Empty on a stopped run, which reports through
    #: ``failure`` instead.
    text: str = ""
    trace: list[RecordedCall] = Field(default_factory=list)
    #: Addressed to the caller: which step stopped it, on what tool, and why.
    failure: str | None = None
    #: One line per step that actually ran, so a fallback run can be told what it
    #: must not do again.
    completed: list[str] = Field(default_factory=list)
    #: How many real model calls the replay made: one ask fill per step that
    #: carried a slot, plus the end-of-run narration. A call that raised is not
    #: counted.
    llm_calls: int = 0
    #: Why a run that completed (``ok=True``) is not trusted: a step came back
    #: empty where the task's runs always had items, or the narration judged the
    #: results wrong. Never set on a stopped run, which reports through ``failure``.
    suspect: str | None = None
    #: Why the end-of-run call did not write the result, on a run where every
    #: step ran anyway (``ok=True``, ``text`` the fallback record of what ran) —
    #: a delivered run, not a broken playbook.
    narration_failed: str | None = None
    #: A Stop on the replay's logged work ended it between steps: nothing to deliver, nothing to hand over.
    stopped: bool = False
    #: It stopped because a model could not tell from what ran: the agent does this run, the playbook stays.
    unsettled: bool = False


@dataclass(frozen=True, slots=True)
class _StepFailure:
    """Why one step stopped the run."""

    position: int
    label: str
    reason: str
    #: A placeholder found nothing in an earlier result: the body no longer fits what came back.
    moved_shape: bool = False
    #: A model could not tell from what ran. The day was odd; nothing says the playbook is wrong.
    unsettled: bool = False


@dataclass
class _Run:
    """Mutable state of one replay, in the order it accumulates."""

    registry: ToolRegistry
    base: RunContext
    configurable: AgentConfigurable
    #: The task's own instructions: the authority on what the write-up says and how.
    instructions: str = ""
    #: The task's recent runs, newest first: what an empty result is judged against.
    recent: Sequence[TaskRunDocument] = ()
    trace: list[RecordedCall] = field(default_factory=list)
    steps: dict[str, StepResult] = field(default_factory=dict)
    #: The steps that had no reason to run; what reads one has none either.
    skipped: set[str] = field(default_factory=set)
    completed: list[str] = field(default_factory=list)
    asks: AskAnswers = field(default_factory=AskAnswers)
    #: The most recent ask call's answers, as the model returned them. ``asks``
    #: is the accumulation across every such call and is what steps read.
    ask_fill: PlaybookAskFill | None = None
    narration: PlaybookNarration | None = None
    #: Real model calls that returned; the replay's cost line.
    llm_calls: int = 0
    #: The first deterministic reason a completed step was not trusted.
    suspect: str | None = None
    #: Set on a dry run: only its allowlisted reads reach a tool.
    position: int = 0
    stopped: bool = False


class ReplaySubject(Protocol):
    """What a replay reads off the body it runs: whose it is, what it is for, its steps."""

    @property
    def user_id(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def steps(self) -> Sequence[PlaybookStep]: ...

    @property
    def log_fields(self) -> dict[str, str]: ...


@dataclass(frozen=True, slots=True)
class CallReplay:
    """What a model-free replay leaves behind: the record, each named step's value, why it stopped."""

    trace: list[RecordedCall]
    values: dict[str, object]
    #: Addressed to the caller, as run_playbook reports it; None when every step ran.
    failure: str | None = None
    #: The stop was a result the body no longer fits, not a call that failed to answer.
    moved_shape: bool = False


async def _new_run(
    subject: ReplaySubject,
    *,
    user: PlaybookUser,
    conversation_id: str,
    stream_id: str,
    trigger: Mapping[str, object],
    recent: Sequence[TaskRunDocument],
) -> _Run:
    configurable: AgentConfigurable = {
        "stream_id": stream_id,
        "user_id": subject.user_id,
        "conversation_id": conversation_id,
        "execution_mode": "background",
        # The task this replay belongs to, so steps keyed by it (the document
        # create-once claim) resolve the same id a dispatched run would.
        "active_task_id": getattr(subject, "task_id", None) or "",
    }
    previous = recent[0].trace if recent else None
    return _Run(
        registry=await get_tool_registry(),
        base=RunContext(
            user=user,
            now=datetime.now(Timezone.parse_strict(user.timezone).tzinfo),
            trigger=trigger,
            last_run=last_run_index(previous) if previous is not None else {},
        ),
        configurable=configurable,
        recent=recent,
    )


async def replay_calls(
    subject: ReplaySubject, *, user: PlaybookUser, conversation_id: str, space: ToolSpace
) -> CallReplay:
    """Replay a body that writes nothing at replay in space, with no model call at all.

    No baseline, no narration: the caller reads the named steps' values itself. A body
    carrying an $ask slot needs a model, so handing one here is a caller bug.
    """
    slots = ask_slots(subject.steps)
    if slots:
        raise ValueError(f"replay_calls runs model-free bodies; {slots[0].key} is an $ask slot")
    run = await _new_run(
        subject,
        user=user,
        conversation_id=conversation_id,
        stream_id=f"playbook_{uuid4().hex}",
        trigger={},
        recent=(),
    )
    if space.read_only:
        run.configurable["read_only"] = True
    failure = await _run_steps(subject, subject.steps, run, space)
    return CallReplay(
        trace=run.trace,
        values={step_id: result.value for step_id, result in run.steps.items()},
        failure=_failure_text(failure, run.completed) if failure is not None else None,
        moved_shape=failure is not None and failure.moved_shape,
    )


@dataclass(frozen=True, slots=True)
class ReplayFire:
    """What one fire hands its replay: its trigger context, and the task's own instructions."""

    #: The webhook payload or batched events, addressable as $trigger.<path>.
    trigger: Mapping[str, object]
    #: The task's prompt: what the write-up says and how it reads.
    instructions: str


async def run_playbook(
    playbook: PlaybookDocument,
    *,
    user: PlaybookUser,
    conversation_id: str,
    stream_id: str,
    fire: ReplayFire,
) -> PlaybookRunResult:
    """Replay playbook and report what happened; a cancel of stream_id stops it before its next call."""
    recent = await task_run_repository.recent_with_trace(
        playbook.task_id, playbook.user_id, limit=PLAYBOOK_SUSPECT_BASELINE_WINDOW
    )
    run = await _new_run(
        playbook,
        user=user,
        conversation_id=conversation_id,
        stream_id=stream_id,
        trigger=fire.trigger,
        recent=recent,
    )
    run.instructions = fire.instructions
    space = ToolSpace(tools=run.registry.get_tool_dict())

    failure = await _run_steps(playbook, playbook.steps, run, space)
    if failure is not None:
        return PlaybookRunResult(
            ok=False,
            trace=run.trace,
            completed=run.completed,
            failure=_failure_text(failure, run.completed),
            llm_calls=run.llm_calls,
            stopped=run.stopped,
            unsettled=failure.unsettled,
        )
    if run.suspect is not None:
        # Stopped on the record's word: no narration, nothing to deliver. The
        # agent finishes this fire from the list of what ran.
        return PlaybookRunResult(
            ok=True,
            trace=run.trace,
            completed=run.completed,
            llm_calls=run.llm_calls,
            suspect=run.suspect,
        )

    narrated = await _narrate_or_fail(playbook, run)
    if isinstance(narrated, _StepFailure):
        return _narration_fallback(run, narrated)
    narration = narrated
    return PlaybookRunResult(
        ok=True,
        text=narration.result,
        trace=run.trace,
        completed=run.completed,
        llm_calls=run.llm_calls,
        suspect=_suspect_verdict(run, narration),
    )


async def _run_steps(
    playbook: ReplaySubject,
    steps: Sequence[PlaybookStep],
    run: _Run,
    space: ToolSpace,
) -> _StepFailure | None:
    """Run the steps in order. The first failure stops everything.

    So does the first step the record shows to be suspect: a fetch that came
    back empty where the previous replay had items is answered by the agent,
    and the steps after it (the send, the create) must not run first on data
    nobody trusts. The agent gets the list of what did run.
    """
    for step in steps:
        run.position += 1
        failure = await _run_step(playbook, step, run, space)
        if failure is not None:
            return failure
        if run.suspect is not None:
            return None
    return None


@dataclass(frozen=True)
class _StepCall:
    """One resolved tool step, as it is about to run.

    The step, its position in the playbook, the tool it runs (seen through
    execute) and the arguments after resolution, as the step's own tool takes them.
    """

    step: ToolStep | ForEachStep
    position: int
    tool_name: str
    args: dict[str, Any]


async def _run_step(
    playbook: ReplaySubject, step: PlaybookStep, run: _Run, space: ToolSpace
) -> _StepFailure | None:
    """Run one step, unless what it reads did not run or its when does not hold."""
    pending = _labels(playbook.steps)[run.position - 1 :]
    missing = steps_read(step) & run.skipped
    if missing:
        _skip(run, step, f"{sorted(missing)[0]} did not run")
        return None
    if isinstance(step, PickStep):
        return await _run_pick(playbook, step, run, pending=pending)
    holds = await _when_holds(playbook, step, run, pending=pending)
    if isinstance(holds, _StepFailure):
        return holds
    if not holds:
        _skip(run, step, "its when did not hold")
        return None
    return await _run_tool_step(playbook, step, run, space, pending=pending)


def _skip(run: _Run, step: PlaybookStep, why: str) -> None:
    run.skipped.add(step.label)
    run.completed.append(f"{step.label} did not run: {why}")


async def _when_holds(
    playbook: ReplaySubject, step: ToolStep | ForEachStep, run: _Run, *, pending: Sequence[str]
) -> bool | _StepFailure:
    """Whether a step runs: its result to look for is there, or the model answered yes."""
    if step.when is None:
        return True
    if isinstance(step.when, AskSlot):
        [asked] = step.when_slots
        failure = await _fill_asks_or_fail(playbook, run, [asked], pending=pending)
        if failure is not None:
            return failure
        answer = _said(run, asked.key)
        if answer in _YES_NO:
            return _YES_NO[answer]
        return _StepFailure(
            run.position,
            step_tool(step),
            f"nothing that ran settles: {asked.slot.prompt}",
            unsettled=True,
        )
    try:
        return bool(resolve_value(step.when, _context(run)))
    except PlaceholderError as exc:
        return _StepFailure(run.position, step_tool(step), exc.message, moved_shape=True)


async def _run_pick(
    playbook: ReplaySubject, step: PickStep, run: _Run, *, pending: Sequence[str]
) -> _StepFailure | None:
    """Have the model make a choice, and keep it for the steps that read it."""
    try:
        options = _options(step, run)
    except PlaceholderError as exc:
        return _StepFailure(run.position, step.id, exc.message, moved_shape=True)
    [slot] = step.ask_slots(step.label)
    asked = replace(slot, options=options)
    failure = await _fill_asks_or_fail(playbook, run, [asked], pending=pending)
    if failure is not None:
        return failure
    choice = run.asks.text(asked.key).strip()
    if choice.casefold() == UNSURE:
        return _StepFailure(
            run.position,
            step.id,
            f"nothing that ran settles: {step.pick.prompt}",
            unsettled=True,
        )
    if options and choice not in options:
        return _StepFailure(run.position, step.id, f"{choice!r} is not one of its options")
    run.steps[step.id] = StepResult(value={PICK_CHOICE_FIELD: choice})
    run.completed.append(f"{step.id} chose {choice}")
    return None


def _options(step: PickStep, run: _Run) -> tuple[str, ...]:
    """Return what a pick is made from, read off this run when it names a list."""
    listed = step.options if isinstance(step.options, list) else None
    if isinstance(step.options, str):
        found = resolve_value(step.options, _context(run))
        if not isinstance(found, list):
            raise PlaceholderError(f"{step.options} is {type(found).__name__}, not a list")
        listed = found
    return tuple(str(option) for option in listed or ())


def _said(run: _Run, key: str) -> str:
    return run.asks.text(key).strip().rstrip(".").casefold()


async def _run_tool_step(
    playbook: ReplaySubject,
    step: ToolStep | ForEachStep,
    run: _Run,
    space: ToolSpace,
    *,
    pending: Sequence[str],
) -> _StepFailure | None:
    """Replay one recorded call, or one per element when the step repeats."""
    position = run.position
    denial = tool_space_denial(step.tool, space)
    if denial is not None:
        return _StepFailure(position, step_tool(step), denial)

    if isinstance(step, ForEachStep):
        return await _run_for_each(playbook, step, run, space, pending=pending)

    if has_ask_slots(step.args):
        failure = await _fill_asks_or_fail(
            playbook, run, step.arg_ask_slots(step.label), pending=pending
        )
        if failure is not None:
            return failure
    return await _replay_one(playbook, step, run, space, prefix=step.label, item=NO_ITEM)


async def _replay_one(
    playbook: ReplaySubject,
    step: ToolStep | ForEachStep,
    run: _Run,
    space: ToolSpace,
    *,
    prefix: str,
    item: object,
) -> _StepFailure | None:
    """Fill, resolve and replay one call. prefix addresses its ask slots."""
    tool_name = step_tool(step)
    position = run.position
    try:
        # Slots first, then placeholders: filling turns a slot into an ordinary
        # string, which resolution then scans like any other authored value.
        filled = fill_ask_slots(step.args, run.asks, key_prefix=prefix)
        args = resolve_args(filled, _context(run, item=item))
    except PlaceholderError as exc:
        return _StepFailure(position, tool_name, exc.message, moved_shape=True)

    call = _StepCall(step=step, position=position, tool_name=tool_name, args=args)
    answered = await _call_step(playbook, run, space, call)
    if isinstance(answered, _StepFailure):
        return answered
    return _record_step(playbook, run, call, answered)


async def _run_for_each(
    playbook: ReplaySubject,
    step: ForEachStep,
    run: _Run,
    space: ToolSpace,
    *,
    pending: Sequence[str],
) -> _StepFailure | None:
    """Replay one call per element of the step's list.

    Zero elements is a completed step, not a failure or suspect — a quiet
    inbox is a quiet Tuesday. Each element's call is recorded on its own, and
    the step's result is the list of what its elements returned.
    """
    found, failure = await _for_each_items(playbook, step, run, pending=pending)
    if failure is not None:
        return failure

    results: list[object] = []
    ran = 0
    for index, item in enumerate(found.elements):
        item_prefix = f"{step.label}[{index}]"
        if has_ask_slots(step.args):
            ask_failure = await _fill_asks_or_fail(
                playbook, run, step.arg_ask_slots(item_prefix), pending=pending, item=item
            )
            if ask_failure is not None:
                return ask_failure
        step_failure = await _replay_one(playbook, step, run, space, prefix=item_prefix, item=item)
        if step_failure is not None:
            return step_failure
        ran += 1
        if step.id:
            results.append(run.steps[step.id].value)
        if run.suspect is not None:
            break

    if step.id:
        # Overwrites the last element's own entry, which _record_step wrote per
        # call: after the loop the step is the whole list, never just its tail.
        run.steps[step.id] = StepResult(value=results)
    # ``items`` is what the source held and ``ran`` what the loop did with it:
    # the gap is the cap or a suspect stop, visible only when the count is
    # taken before the cap.
    log.set_ns("playbook", for_each={"step": step.label, "items": found.total, "ran": ran})
    return None


def _items_not_in_results(items: Sequence[str], run: _Run) -> list[str]:
    """Return the picked items that appear nowhere in what the run's steps returned."""
    texts = [json.dumps(result.value, default=str) for result in run.steps.values()]
    return [item for item in items if not any(item in text for text in texts)]


@dataclass(frozen=True, slots=True)
class _ForEachItems:
    """What a for_each source held: the elements that run (capped) and how many there were."""

    elements: list[object]
    total: int


_NO_ITEMS = _ForEachItems(elements=[], total=0)


async def _for_each_items(
    playbook: ReplaySubject,
    step: ForEachStep,
    run: _Run,
    *,
    pending: Sequence[str],
) -> tuple[_ForEachItems, _StepFailure | None]:
    """Return the elements this step repeats over, capped at its max_items."""
    source = step.for_each
    if isinstance(source, AskSlot):
        failure = await _fill_asks_or_fail(
            playbook,
            run,
            [LocatedAsk(key=step.source_key, slot=source, kind=AskKind.ITEMS)],
            pending=pending,
        )
        if failure is not None:
            return _NO_ITEMS, failure
        picked = run.asks.items(step.source_key)
        invented = _items_not_in_results(picked, run)
        if invented:
            # Seen live: the pick came back with one id a character off, and
            # the tool errored mid-loop. A pick is a copy from the results
            # above, never a value of the model's own.
            return _NO_ITEMS, _StepFailure(
                run.position,
                step_tool(step),
                f"{step.source_key} picked {invented[0]!r}, which appears in no result this "
                "run produced; a for_each pick copies items from the results above",
            )
        raw: object = picked
    else:
        try:
            raw = resolve_value(source, _context(run))
        except PlaceholderError as exc:
            return _NO_ITEMS, _StepFailure(
                run.position, step_tool(step), exc.message, moved_shape=True
            )

    if raw is None:
        return _NO_ITEMS, None
    if not isinstance(raw, list):
        return _NO_ITEMS, _StepFailure(
            run.position,
            step_tool(step),
            f"for_each needs a list to repeat over, but {source!r} resolved to "
            f"{type(raw).__name__}",
            moved_shape=True,
        )
    # Duplicate picks (the same email re-picked on a re-fire) run once; max_items
    # is guaranteed by the model validator and applied after dedupe so a source
    # that grew past it costs the ceiling, never the whole list.
    seen: set[str] = set()
    elements: list[object] = []
    for item in raw:
        marker = json.dumps(item, sort_keys=True, default=str)
        if marker not in seen:
            seen.add(marker)
            elements.append(item)
    return _ForEachItems(elements=elements[: step.max_items], total=len(elements)), None


async def _primary_account_segment(user_id: str, tool_name: str) -> str:
    """Return the primary account's connected id for a doc tool (dispatch's segment twin)."""
    toolkit = tool_name.partition("_")[0].lower()
    integration = next(
        (
            candidate
            for candidate in known_integrations()
            if candidate.managed_by == MANAGED_BY_COMPOSIO and candidate.provider == toolkit
        ),
        None,
    )
    if integration is None:
        return ""
    try:
        record = await user_integration_repository.get_for_user(user_id, integration.id)
    except Exception as exc:
        # The graph dispatch re-derives the segment authoritatively; a failed
        # pre-check lookup only loses the shortcut, never correctness.
        log.warning(
            f"{LogTag.WORKFLOW} Playbook primary-account segment lookup failed",
            integration_id=integration.id,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return ""
    if record is None:
        return ""
    if not record.primary_account_id:
        return ""
    primary = next(
        (account for account in record.accounts if account.id == record.primary_account_id),
        None,
    )
    return primary.connected_account_id if primary is not None else ""


async def _pre_step_answer(
    playbook: ReplaySubject, run: _Run, call: _StepCall
) -> tuple[str | None, ToolMessage | _StepFailure | None]:
    """Answer a step before it runs: a stop, or a prior create.

    The doc key rides along so a clean create is kept under it afterwards.
    Lookup failures are reported steps, never raises past the record.
    """
    configurable: AgentConfigurable = run.configurable
    stream_id = configurable["stream_id"]
    if stream_id is not None and await stop_requested(stream_id):
        run.stopped = True
        return None, _StepFailure(call.position, call.tool_name, "the replay was stopped")
    # Logical create-once, the replay twin of the dispatch guard: the same
    # document must not be created by another run of this task.
    if call.step.tool not in DOC_CREATE_TOOLS:
        return None, None
    view = AgentConfigurableView.model_validate(run.configurable)
    if not view.user_id or not view.active_task_id:
        return None, None
    doc_key = doc_create_key(
        view.user_id,
        view.active_task_id,
        call.tool_name,
        call.args,
        await _primary_account_segment(view.user_id, call.tool_name),
    )
    try:
        prior = await claimed_doc_create(doc_key)
    except Exception as exc:
        log.exception(
            f"{LogTag.WORKFLOW} Playbook doc-create lookup failed",
            **playbook.log_fields,
            tool_name=call.tool_name,
            error_type=type(exc).__name__,
        )
        return doc_key, _StepFailure(
            call.position, call.tool_name, f"doc-create lookup failed: {exc}"
        )
    if prior is None:
        return doc_key, None
    return doc_key, ToolMessage(
        content=json.dumps(prior.output, default=str),
        tool_call_id=f"doc_create_reused_{call.position}",
    )


async def _replay_or_failure(
    playbook: ReplaySubject, run: _Run, space: ToolSpace, call: _StepCall
) -> ToolMessage | _StepFailure:
    """Run the call through the graph; a raise or an empty result is a stopped step."""
    try:
        message = await _replay_call(ScriptedCall(name=call.step.tool, args=call.args), run, space)
    except Exception as exc:
        log.exception(
            f"{LogTag.WORKFLOW} Playbook step raised instead of returning a result",
            **playbook.log_fields,
            tool_name=call.tool_name,
            error_type=type(exc).__name__,
        )
        return _StepFailure(call.position, call.tool_name, f"raised {type(exc).__name__}: {exc}")
    if message is None:
        return _StepFailure(
            call.position, call.tool_name, "the graph produced no result for this call"
        )
    return message


async def _keep_doc_create(
    playbook: ReplaySubject, call: _StepCall, doc_key: str, text: str
) -> _StepFailure | None:
    """Keep a clean create; a failed keep is a reported step with the trace intact."""
    try:
        await keep_doc_create(doc_key, StoredEffect.of(call.tool_name, parse_result(text), None))
    except Exception as exc:
        log.exception(
            f"{LogTag.WORKFLOW} Playbook doc-create keep failed",
            **playbook.log_fields,
            tool_name=call.tool_name,
            error_type=type(exc).__name__,
        )
        return _StepFailure(
            call.position, call.tool_name, f"doc-create claim could not be kept: {exc}"
        )
    return None


async def _call_step(
    playbook: ReplaySubject, run: _Run, space: ToolSpace, call: _StepCall
) -> ToolMessage | _StepFailure:
    """Replay the call; the message it produced, or why it produced none."""
    # A raise out of the graph is a stopped step, not a dead run: the steps
    # before it already had their side effects, and only a result that carries
    # the trace lets the worker hand the rest to the agent without repeating them.
    doc_key, early = await _pre_step_answer(playbook, run, call)
    if early is not None:
        return early
    answered = await _replay_or_failure(playbook, run, space, call)
    if isinstance(answered, _StepFailure):
        return answered
    message = answered

    text = message.content if isinstance(message.content, str) else str(message.content)

    # The gate's verdict IS the result: a background replay has no live client
    # to ask, so it stays refused. Deliberately not recorded — a trace entry
    # here would tell the next run's $last_run that this tool answered.
    if message.additional_kwargs.get(HIL_STATUS_KWARG):
        return _StepFailure(call.position, call.tool_name, f"refused by the approval gate: {text}")
    # Only a clean create is kept: an error status or a failure envelope stored
    # here would answer later re-fires with the failure instead of retrying.
    if (
        doc_key is not None
        and message.status != "error"
        and _envelope_failure(parse_result(text)) is None
    ):
        failure = await _keep_doc_create(playbook, call, doc_key, text)
        if failure is not None:
            return failure
    return message


def _record_step(
    playbook: ReplaySubject,
    run: _Run,
    call: _StepCall,
    message: ToolMessage,
) -> _StepFailure | None:
    """Put the call on the record and read its result.

    Returns a failure when the result is one the run cannot trust or keep.
    """
    tool_name, position, step = call.tool_name, call.position, call.step
    text = message.content if isinstance(message.content, str) else str(message.content)

    # The record is the run's contract: a call that ran but cannot be recorded
    # stops the run as a report, never as a raise that loses the steps before it.
    try:
        ran = _record(run, call, text)
    except ValidationError as exc:
        log.exception(
            f"{LogTag.WORKFLOW} Playbook step ran but its result could not be recorded",
            **playbook.log_fields,
            tool_name=tool_name,
            error_type=type(exc).__name__,
        )
        return _StepFailure(
            position, tool_name, f"ran, but its result could not be recorded ({exc.title})"
        )
    if message.status == "error":
        return _StepFailure(position, tool_name, text)
    value = parse_result(text)
    # A tool that catches its own failure answers with a success-shaped
    # message carrying an error envelope; that is a failed step, not a result.
    reported = _envelope_failure(value)
    if reported is not None:
        return _StepFailure(position, tool_name, reported)

    if step.id:
        info: OffloadInfo | None = read_offload(message)
        run.steps[step.id] = StepResult(value=value, file=info["path"] if info else None)
    if run.suspect is None:
        run.suspect = _empty_where_previous_had_items(tool_name, value, run.recent)
    # This line is the model's only view of what the tool returned, and it has
    # to write the user's result from it: bounded for the model, not the record.
    shown = build_result_digest(text, max_chars=_NARRATION_RESULT_MAX_CHARS)
    run.completed.append(f"{step.label} ({tool_name} {_shown_args(ran.args)}) -> {shown}")
    return None


def _shown_args(args: Mapping[str, object]) -> str:
    rendered = json.dumps(args, separators=(",", ":"), default=str)
    if len(rendered) <= _NARRATION_ARGS_MAX_CHARS:
        return rendered
    return rendered[:_NARRATION_ARGS_MAX_CHARS] + "..."


async def _replay_call(call: ScriptedCall, run: _Run, space: ToolSpace) -> ToolMessage | None:
    """Run one recorded call through its own scripted graph; None if it produced none.

    Everything a tool needs at runtime comes from the graph, as with an agent turn.
    Accounting is off: a replay runs calls a real run already made.
    """
    messages = await run_tool_graph(
        ScriptedModel(script=[call]),
        space.tools,
        [],
        agent_name=_REPLAY_AGENT_NAME,
        configurable=run.configurable.copy(),
        accounting=AccountingOptions(enabled=False, recursion_limit=_REPLAY_RECURSION_LIMIT),
    )
    return next(
        (message for message in reversed(messages) if isinstance(message, ToolMessage)),
        None,
    )


def _envelope_failure(value: object) -> str | None:
    """Return what a JSON envelope says went wrong, quoted short, or None when nothing did."""
    reported = envelope_failure(value)
    return reported[:_FAILURE_QUOTE_MAX_CHARS] if reported is not None else None


def _empty_where_previous_had_items(
    tool_name: str, value: object, recent: Sequence[TaskRunDocument]
) -> str | None:
    """Return why an empty result is suspect: the task's runs found items here and never nothing.

    A filter that silently stopped working looks like a quiet day. An empty replay is only known to
    be one when a later replay found something, which stays in recent longer than it does: a call
    that broke for good is doubted again once the last real quiet day is gone.
    """
    if not carries_no_data(value):
        return None
    newest_found: int | None = None
    is_proven = False
    for run in recent:
        answers = _believed_answers(run, tool_name, is_proven=is_proven)
        if any(carries_no_data(answer) and envelope_failure(answer) is None for answer in answers):
            return None
        found = _items_found(run, tool_name)
        newest_found = newest_found or found
        is_proven = is_proven or (found is not None and run.run_mode is RunMode.REPLAY)
    if newest_found is None:
        return None
    return f"{tool_name} returned no items where the last run with results had {newest_found}"


def _believed_answers(run: TaskRunDocument, tool_name: str, *, is_proven: bool) -> list[object]:
    """Return what the tool answered in this run, as far as an empty answer among it can be believed.

    The agent that took over from a doubted replay was sent to look again: what it found itself
    counts, and when it did not look, it let the replay's answer stand.
    """
    if run.status != "success" or (run.run_mode is RunMode.REPLAY and not is_proven):
        return []
    calls = [call for call in run.trace if call.tool_name == tool_name]
    own = [call for call in calls if not call.replayed]
    return [parse_result(call.result_digest) for call in own or calls]


def _items_found(run: TaskRunDocument, tool_name: str) -> int | None:
    """Return how many items the run's last call of the tool with any came back with."""
    for call in reversed(run.trace):
        found = largest_list_len(parse_result(call.result_digest))
        if call.tool_name == tool_name and found:
            return found
    return None


def _suspect_verdict(run: _Run, narration: PlaybookNarration) -> str | None:
    """Return the deterministic reason first; the narration's verdict only fills a gap."""
    if run.suspect is not None:
        return run.suspect
    if narration.outcome != "suspect":
        return None
    return narration.reason or "the narration judged the results suspect"


def _record(run: _Run, call: _StepCall, text: str) -> RecordedCall:
    """Append the call to the trace the moment it resolves, as an agent's run records the same one.

    Appended before the caller decides what the result means, so a step that
    fails after a side effect is still on the record.
    """
    name, args = unwrap_execute_call(call.step.tool, call.args)
    category = run.registry.get_category_of_tool(name)
    ran = RecordedCall(
        tool_name=name,
        tool_category="" if category == UNKNOWN_TOOL_CATEGORY else category,
        args=args,
        result_digest=build_result_digest(text),
        replayed=True,
        proxied=name != call.step.tool,
        account=execute_call_note(call.step.tool, call.args, "account"),
    )
    run.trace.append(ran)
    return ran


def _context(run: _Run, *, item: object = NO_ITEM) -> RunContext:
    """Return the run's fixed context plus everything it has produced so far.

    item is the element a for_each step is on; outside one it stays the
    sentinel, and $item raises rather than resolving to a stray value.
    """
    base = run.base
    return RunContext(
        user=base.user,
        now=base.now,
        trigger=base.trigger,
        steps=run.steps,
        last_run=base.last_run,
        asks=run.asks,
        item=item,
    )


async def _fill_asks_or_fail(
    playbook: ReplaySubject,
    run: _Run,
    located: Sequence[LocatedAsk],
    *,
    pending: Sequence[str],
    item: object = NO_ITEM,
) -> _StepFailure | None:
    """Run the ask fill; a raise becomes the failure that stops the run.

    Positioned at the step that needed the asks, so the report says that step
    never ran and what had completed by the time the model call died.
    """
    try:
        await _fill_asks(playbook, run, located, pending=pending, item=item)
    except Exception as exc:
        return _model_call_failure(playbook, run, _ASK_FILL_LABEL, exc)
    return None


async def _narrate_or_fail(
    playbook: PlaybookDocument, run: _Run
) -> PlaybookNarration | _StepFailure:
    """Run the narration; a raise comes back as the reason it wrote nothing.

    Positioned at the last step, so the reason still says every step had
    completed by the time the model call died. The caller turns it into a
    completed run, not a stopped one — see _narration_fallback.
    """
    try:
        return await _narrate(playbook, run)
    except Exception as exc:
        return _model_call_failure(playbook, run, _NARRATION_LABEL, exc)


def _model_call_failure(
    playbook: ReplaySubject, run: _Run, label: str, exc: Exception
) -> _StepFailure:
    log.exception(
        f"{LogTag.WORKFLOW} Playbook model call raised",
        **playbook.log_fields,
        call=label,
        error_type=type(exc).__name__,
    )
    return _StepFailure(run.position, label, f"the {label} raised {type(exc).__name__}: {exc}")


async def _fill_asks(
    playbook: ReplaySubject,
    run: _Run,
    located: Sequence[LocatedAsk],
    *,
    pending: Sequence[str],
    item: object = NO_ITEM,
) -> PlaybookAskFill:
    """Return the model call for one step's ask slots, made just before that step runs.

    Scoped to one step (not the whole playbook) since a slot's instruction
    may only be answerable from what already ran. pending lists steps not
    yet run, so the model knows what its answer feeds. Result/verdict are
    not written here — the run's outcome isn't known yet.
    """
    fill = await _structured_call(
        playbook,
        run,
        PlaybookAskFill,
        PLAYBOOK_ASK_PROMPT.format(
            description=playbook.description,
            completed="\n".join(run.completed) or "nothing yet",
            remaining="\n".join(pending),
            asks=_render_asks(located),
            element=_render_element(item),
        ),
        label="playbook_ask_fill",
    )
    run.ask_fill = fill
    run.asks.record(fill, located)
    missing = run.asks.unwritten(located)
    if missing:
        log.warning(
            f"{LogTag.WORKFLOW} Playbook ask fill wrote nothing for some slots",
            **playbook.log_fields,
            missing_asks=missing,
        )
    return fill


async def _narrate(playbook: PlaybookDocument, run: _Run) -> PlaybookNarration:
    """Return the end-of-run model call: the user's result and a verdict on what ran.

    Written from the task's own instructions and every step's result, never the
    recorded playbook's wording, so a frozen recipe decides how data is fetched and
    nothing about how the result reads. The filled asks ride along for context only.
    """
    narration = await _structured_call(
        playbook,
        run,
        PlaybookNarration,
        PLAYBOOK_NARRATION_PROMPT.format(
            instructions=run.instructions,
            completed="\n".join(run.completed) or "nothing",
            asks=run.asks.render(),
        ),
        label="playbook_narration",
    )
    run.narration = narration
    return narration


_Structured = TypeVar("_Structured", PlaybookAskFill, PlaybookNarration)


class ModelWroteNothing(RuntimeError):
    """A structured model call answered without the object it was asked for.

    The structured runnable hands back None when the model replies in prose
    instead of the schema. That is the same event as the call raising, so it
    takes the same path: the ask fill stops the step, the narration falls back
    to the record of what ran.
    """


async def _structured_call(
    playbook: ReplaySubject,
    run: _Run,
    schema: type[_Structured],
    prompt: str,
    *,
    label: str,
) -> _Structured:
    """One metered structured call; None from the runnable is a failure, not a value."""
    reply: _Structured | None = await ainvoke_structured(
        schema, prompt, label=label, config=metered_config(playbook.user_id)
    )
    run.llm_calls += 1
    if reply is None:
        raise ModelWroteNothing(f"the {label} call answered without a {schema.__name__}")
    return reply


def _labels(steps: Sequence[PlaybookStep]) -> list[str]:
    """Every step in execution order, as positions count them."""
    return [
        f"{step.id} (a choice)"
        if isinstance(step, PickStep)
        else f"{step.label} ({step_tool(step)})"
        for step in steps
    ]


def _render_element(item: object) -> str:
    """Return the current for_each element for the ask prompt, or nothing outside one."""
    if item is NO_ITEM:
        return ""
    rendered = item if isinstance(item, str) else json.dumps(item, default=str)
    return PLAYBOOK_ASK_ELEMENT.format(element=_bounded_line(str(rendered)))


def _render_asks(located: Sequence[LocatedAsk]) -> str:
    """Return the slots to write, as one ask call is shown them.

    One line per slot, keyed exactly as the runner will look the answer back up.
    There is no "works from" line: a slot is filled from everything listed as
    already run, because it has no way to name a subset of it.
    """
    if not located:
        return "none"
    lines: list[str] = []
    for ask in located:
        lines.append(f"- {ask.key}: {ask.slot.prompt}")
        if (takes := _takes(ask)) is not None:
            lines.append(f"  answer: {takes}")
            continue
        # A per-slot cap cannot be enforced through the API when one call writes
        # several slots, so it is stated to the model as the budget it is.
        lines.append(f"  budget: about {ask.slot.max_tokens} tokens")
    return "\n".join(lines)


def _takes(ask: LocatedAsk) -> str | None:
    """Return the only words a yes-or-no or a choice may be answered with; None for any other slot."""
    if ask.kind is AskKind.YES_NO:
        return f"yes, no, or {UNSURE} when what ran does not settle it"
    if ask.kind is AskKind.CHOICE:
        among = f"exactly one of {json.dumps(ask.options)}" if ask.options else "the choice alone"
        return f"{among}, or {UNSURE} when what ran does not settle it"
    return None


def completed_block(completed: Sequence[str]) -> str:
    """Return what ran, one bounded line each, as a brief quotes it back to a reader."""
    return "\n".join(f"- {_bounded_line(line)}" for line in completed) or "- nothing"


def _bounded_line(line: str) -> str:
    return line if len(line) <= FALLBACK_LINE_MAX_CHARS else line[:FALLBACK_LINE_MAX_CHARS] + "..."


def _narration_fallback(run: _Run, failure: _StepFailure) -> PlaybookRunResult:
    """Every step ran and only the sentence about them could not be written.

    Prod: 13 of 15 failed replays were exactly this — reporting it as a
    stopped run sent the next fire to a ~20-call heal run against a sequence
    that had just done its job. suspect stays unset: the narration produces
    the verdict, and it never spoke.
    """
    return PlaybookRunResult(
        ok=True,
        text=PLAYBOOK_NARRATION_FALLBACK_TEMPLATE.format(
            reason=failure.reason, completed=completed_block(run.completed)
        ),
        trace=run.trace,
        completed=run.completed,
        llm_calls=run.llm_calls,
        narration_failed=failure.reason,
    )


def _failure_text(failure: _StepFailure, completed: Sequence[str]) -> str:
    """Return the stopped run as a report to the caller, not as an exception."""
    done = (
        "; ".join(line[:_FAILURE_QUOTE_MAX_CHARS] for line in completed) if completed else "nothing"
    )
    return (
        f"Playbook stopped at step {failure.position} ({failure.label}): {failure.reason}. "
        f"Completed: {done}. Nothing after that step ran."
    )
