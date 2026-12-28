from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import json
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants.agents import TOOL_RESULT_FETCHED_AT_KEY, TOOL_RESULT_NOTE_SEPARATOR
from app.constants.workflows import WorkflowDelivery
from app.models.document_models import Document
from app.models.field_types import NonBlankStr
from app.models.workflow_models import TriggerType
from app.schemas.common import ResponseModel
from app.utils.narrowing import is_json_array, is_json_object

#: How much of a tool's result is kept on the record. Enough to tell the next run
#: what came back (ids, a count, a cursor) without storing message bodies — the
#: whole point is that a run's history stops growing with the number of runs.
RESULT_DIGEST_MAX_CHARS = 4000


def build_result_digest(output: object, max_chars: int = RESULT_DIGEST_MAX_CHARS) -> str:
    """A tool's result, always within ``max_chars`` and never cut mid-structure.

    The digest is not decoration. ``$last_run.<TOOL>.<path>`` resolves against
    it and a replay's narration reads it as what the tool returned, so a blind
    slice breaks both at once: JSON cut mid-token stops parsing, a cursor then
    silently resolves to nothing, and the narration describes a fragment as if
    it were the whole result. A JSON payload is therefore re-serialised compactly
    and, when it still does not fit, has its long strings cut and marked, then
    loses whole elements off the end rather than half of one. Only a result that
    is not JSON is truncated as text.

    The bound is guaranteed for every input: ``RecordedCall.result_digest``
    enforces it, and a record that fails to build after the tool already ran
    loses the trace the run was keeping.

    The record uses the default bound so history stops growing with the number
    of runs; a reader that writes from the result (a replay's narration) passes
    a bound sized for what a model can read, not for what a document can hold.
    """
    if output is None:
        return ""
    text = output if isinstance(output, str) else str(output)
    if len(text) <= max_chars:
        return text
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return text[:max_chars]
    return _bounded_json(value, max_chars)


def _compact(value: object) -> str:
    """Compact JSON, so the bound buys content rather than whitespace."""
    return json.dumps(value, separators=(",", ":"))


#: Longest string a value keeps once it has to be trimmed to fit. Ids, subjects
#: and dates survive whole; a body is cut, and says so.
_ELEMENT_STRING_MAX_CHARS = 200
RECORD_CUT_MARKER = "…[cut]"
_CUT_MARKER = RECORD_CUT_MARKER


def _trim_strings(value: object, limit: int) -> object:
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + _CUT_MARKER
    if isinstance(value, list):
        return [_trim_strings(item, limit) for item in value]
    if isinstance(value, dict):
        return {key: _trim_strings(item, limit) for key, item in value.items()}
    return value


def _fit_elements(
    items: list[object], rebuild: Callable[[list[object]], object], max_chars: int
) -> str | None:
    """The value with elements shed off the end until it fits; ``None`` when not
    even the first element fits, so the caller keeps cutting strings instead of
    recording a list that had items as an empty one."""
    kept: list[object] = []
    for item in items:
        kept.append(item)
        if len(_compact(rebuild(kept))) > max_chars:
            kept.pop()
            break
    if items and not kept:
        return None
    return _compact(rebuild(kept))


def _bounded_json(value: object, max_chars: int) -> str:
    """``value`` as compact JSON within the bound, valid JSON wherever that is possible.

    Long strings are cut before any element is shed: three emails whose bodies
    each outweigh the bound must be recorded as three cut emails, not one whole
    one, because the ids and subjects are the record and the bodies are not.
    The cut applies to the whole value, so a big non-list sibling (a page's
    ``html`` beside its ``links``) cannot hold the digest over the bound. When
    that still does not fit, whole elements are shed off the end of the largest
    list; when even that is not enough the string limit halves and both steps
    repeat, down to strings that are only their cut marker. A value with no
    strings left to cut and still too big is the one case sliced as text.
    """
    digest = _compact(value)
    if len(digest) <= max_chars:
        return digest
    limit = _ELEMENT_STRING_MAX_CHARS
    while True:
        trimmed = _trim_strings(value, limit)
        items, rebuild = _largest_sequence(trimmed)
        fitted = _compact(trimmed) if items is None else _fit_elements(items, rebuild, max_chars)
        if fitted is not None:
            digest = fitted
            if len(digest) <= max_chars:
                return digest
        if limit == 0:
            return digest[:max_chars]
        limit //= 2


def _as_is(items: list[object]) -> object:
    return items


def _largest_sequence(
    value: object,
) -> tuple[list[object] | None, Callable[[list[object]], object]]:
    """The list inside ``value`` worth shedding, and how to put it back.

    Searched at any depth under dicts, because tool results are envelopes: the
    list that carries the bulk sits under ``data``, and a search that stopped
    at the top level found nothing to shed and fell back to a blind slice.
    """
    if is_json_array(value):
        return value, _as_is
    if not is_json_object(value):
        return None, _as_is

    best: list[object] | None = None
    best_rebuild: Callable[[list[object]], object] = _as_is
    # Any sentinel below 2 is equivalent: a candidate is compact JSON of a list,
    # never shorter than "[]", so the first one always wins the comparison.
    best_size = -1  # pragma: no mutate
    for key, child in value.items():
        items, rebuild_child = _largest_sequence(child)
        if items is None:
            continue
        size = len(_compact(items))
        if size > best_size:
            best, best_size = items, size

            def rebuild(
                replacement: list[object],
                key: str = key,
                rebuild_child: Callable[[list[object]], object] = rebuild_child,
            ) -> object:
                return {**value, key: rebuild_child(replacement)}

            best_rebuild = rebuild
    return best, best_rebuild


_RESULT_DECODER = json.JSONDecoder()


class ToolResultEnvelope(BaseModel):
    """The failure flags a tool result may carry: GAIA tools' success, Composio's successful, and error."""

    model_config = ConfigDict(extra="ignore")

    success: object = None
    successful: object = None
    ok: object = None
    error: object = None

    @property
    def failed(self) -> bool:
        """Whether any failure flag is False or the error is non-empty."""
        return (
            self.success is False
            or self.successful is False
            or self.ok is False
            or bool(self.error)
        )


def parse_result(text: str) -> object:
    """A tool result as JSON when it is a JSON document, and as its own text otherwise.

    The document may be followed by a note a middleware appended for the model
    after ``TOOL_RESULT_NOTE_SEPARATOR``; the note is not part of the result.
    Anything else after a document means the text was never a document ("3
    items found" starts with a number and is prose).
    """
    body = text.lstrip()
    try:
        value, end = _RESULT_DECODER.raw_decode(body)
    except ValueError:
        return text
    rest = body[end:]
    if rest.strip() and not rest.startswith(TOOL_RESULT_NOTE_SEPARATOR):
        return text
    return value


class _ToolEnvelope(BaseModel):
    """The failure fields of a tool's JSON envelope; a tool may set any, all or none.

    object, not bool/str: only a literal False success means failure, and
    error/message are quoted whatever their type, so nothing may be coerced.
    """

    model_config = ConfigDict(extra="ignore")

    success: object = None
    error: object = None
    message: object = None


def envelope_failure(value: object) -> str | None:
    """Return what a JSON envelope says went wrong, or None when it reports no failure."""
    if not isinstance(value, dict):
        return None
    if not ToolResultEnvelope.model_validate(value).failed:
        return None
    envelope = _ToolEnvelope.model_validate(value)
    return str(envelope.error or envelope.message or "the tool reported success=false")


def carries_no_data(value: object) -> bool:
    """Whether a tool's result came back with nothing in it.

    ``largest_list_len`` answers a different question: it finds the largest list
    ANYWHERE in the result, so an empty attribute of a record the call did
    return reads as "no items". ``create_todo`` answers with the todo it just
    made, whose ``labels`` is ``[]`` when the caller passed none, and four of
    the eight suspect playbooks in production were exactly that.

    So the question here is whether the result carries any DATA. Empty lists,
    empty dicts, empty strings and nulls are not data. Booleans are not data
    either: ``successful: true`` is the provider envelope's bookkeeping, present
    on every result whether or not it found anything. Anything left over, a
    string, a number, or a list with something in it, means the call answered
    with something and the run has no gap to paper over.
    """
    if isinstance(value, bool) or value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (int, float)):
        # A zero count is the tool saying it found nothing, not a finding.
        # Results carry their own tally next to the list ("fetched_count": 0,
        # "messages": []), and reading that as data would defeat the check.
        return value == 0
    if isinstance(value, Mapping):
        return all(
            carries_no_data(item)
            for key, item in value.items()
            if key != TOOL_RESULT_FETCHED_AT_KEY
        )
    if isinstance(value, list):
        return all(carries_no_data(item) for item in value)
    return False


def largest_list_len(value: object) -> int | None:
    """Length of the largest list anywhere inside ``value``; ``None`` when it has none.

    Tool results are envelopes (``{"data": {"messages": [...]}}``), so "did this
    call return any items" has to look past the top level. Shared by the replay's
    empty-result check and the handoff call record, so both agree on what empty
    means.
    """
    best: int | None = None
    if is_json_array(value):
        best = len(value)
        children = list(value)
    elif is_json_object(value):
        children = list(value.values())
    else:
        return None
    for child in children:
        nested = largest_list_len(child)
        # On a tie, re-assigning an equal int is a no-op, so > and >= are
        # equivalent here; the strict form documents first-wins.
        if nested is not None and (best is None or nested > best):  # pragma: no mutate
            best = nested
    return best


# An execution is created running, then written once when it ends. Neither skipped (it never
# ran) nor stopped (the user's own Stop) is a failure.
WorkflowExecutionStatus = Literal["running", "success", "failed", "skipped", "stopped"]


class RunEndReason(StrEnum):
    """Why a run that did not succeed ended; a successful or running one has none."""

    OVERLAPPED = "overlapped"
    UNPAID = "unpaid"
    OWNER_DORMANT = "owner_dormant"
    ONBOARDING_INCOMPLETE = "onboarding_incomplete"
    AWAITING_ANSWER = "awaiting_answer"
    NOT_CONNECTED = "not_connected"
    QUOTA_EXHAUSTED = "quota_exhausted"
    COST_BUDGET = "cost_budget"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"
    AGENT_ERROR = "agent_error"
    PLAYBOOK_FALLBACK_FAILED = "playbook_fallback_failed"
    STOPPED_BY_USER = "stopped_by_user"


#: The reasons a fire was refused before it ran: exactly what a skipped run may carry.
SKIP_END_REASONS: frozenset[RunEndReason] = frozenset(
    {
        RunEndReason.OVERLAPPED,
        RunEndReason.UNPAID,
        RunEndReason.OWNER_DORMANT,
        RunEndReason.ONBOARDING_INCOMPLETE,
        RunEndReason.AWAITING_ANSWER,
        RunEndReason.NOT_CONNECTED,
        RunEndReason.QUOTA_EXHAUSTED,
        RunEndReason.COST_BUDGET,
    }
)


class RunMode(StrEnum):
    """Which path carried a run: the agent, a playbook replay, or a system pipeline."""

    REPLAY = "replay"
    AGENT = "agent"
    HEAL = "heal"
    REPLAY_FALLBACK = "replay_fallback"
    SYSTEM = "system"


class RunPathReason(StrEnum):
    """Why a run took its path: the playbook check's verdict, stored on the run and on its wide event."""

    WAIT_MET = "wait_met"
    LOOKUP_FAILED = "lookup_failed"
    NO_PLAYBOOK = "no_playbook"
    STALE_WORKFLOW_HASH = "stale_workflow_hash"
    HEAL_ATTEMPTS_EXHAUSTED = "heal_attempts_exhausted"
    HEAL = "heal"
    STOPPED_BY_USER = "stopped_by_user"
    WORKFLOW_HASH_MATCH = "workflow_hash_match"
    REPLAY_STOPPED = "replay_stopped"
    REPLAY_SUSPECT = "replay_suspect"


class RecordedCall(BaseModel):
    """One tool call as it actually ran, recorded by app.agents.tools.invocation.

    args is what makes this useful: it is the material an agent reads to author
    a playbook, and the cursor a later run picks up from.
    """

    model_config = ConfigDict(extra="ignore")

    tool_name: str
    tool_category: str = ""
    #: The subagent whose graph ran it (a spawned subagent), None for the executor.
    subagent_id: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    result_digest: str = Field(
        default="", max_length=RESULT_DIGEST_MAX_CHARS, description="Bounded result summary"
    )
    #: True when a playbook replay made the call. The replay's empty-vs-previous
    #: check compares only against replayed calls: an agent run probes the same
    #: tool broadly, and its full result is not what the frozen call returned.
    replayed: bool = False
    #: True when the tool raised instead of returning; result_digest holds the error.
    failed: bool = False
    #: True when the call ran through the execute proxy, as a replay must run it again.
    proxied: bool = False
    #: The connected account a proxied call named; None is the primary.
    account: str | None = None


class WorkflowExecution(ResponseModel):
    """A single workflow execution record."""

    execution_id: NonBlankStr = Field(description="Unique execution identifier")
    workflow_id: str = Field(description="ID of the workflow that was executed")
    user_id: str = Field(description="ID of the user who owns the workflow")
    status: WorkflowExecutionStatus = Field(
        default="running", description="Current status of the execution"
    )
    started_at: datetime = Field(description="When the execution started")
    completed_at: datetime | None = Field(default=None, description="When the execution completed")
    duration_seconds: float | None = Field(
        default=None, description="Execution duration in seconds"
    )
    conversation_id: str | None = Field(
        default=None, description="Conversation containing the full execution"
    )
    summary: str | None = Field(
        default=None, description="Brief summary of what the execution accomplished"
    )
    error_message: str | None = Field(default=None, description="Error message if execution failed")
    trigger_type: TriggerType = Field(
        default=TriggerType.MANUAL,
        description="What triggered the execution: manual, schedule, integration, or a tracked todo",
    )
    end_reason: RunEndReason | None = Field(
        default=None,
        description="Why the run failed, was skipped or was stopped; None while it runs or succeeded",
    )
    run_mode: RunMode = Field(
        default=RunMode.AGENT, description="Which path carried the run; agent until one is chosen"
    )
    playbook_id: str | None = Field(
        default=None, description="The playbook the run replayed or healed"
    )
    playbook_reason: RunPathReason | None = Field(
        default=None, description="Why the run took its path, as the playbook check decided"
    )
    scheduled_for: datetime | None = Field(
        default=None, description="The schedule occurrence the run fired for"
    )
    delivery: WorkflowDelivery | None = Field(
        default=None, description="How the result reached the user; None when nothing was delivered"
    )
    notification_id: str | None = Field(
        default=None, description="The notification that carried the result"
    )


class WorkflowExecutionsResponse(ResponseModel):
    """Response for workflow executions list endpoint."""

    executions: list[WorkflowExecution] = Field(
        default_factory=list, description="List of workflow executions"
    )
    total: int = Field(default=0, description="Total number of executions")
    has_more: bool = Field(default=False, description="Whether there are more executions to load")


class WorkflowExecutionDocument(WorkflowExecution, Document):
    """A workflow execution as stored.

    Identity is the business key ``execution_id``; the inherited ``id`` is unused. Being a subclass of
    ``WorkflowExecution`` it doubles as the API/read model directly.
    """

    #: What this run did, in order. Replaces the LangGraph checkpoint as how a
    #: workflow remembers itself: the previous run's trace is injected into the
    #: next run's opening message, instead of re-sending history as a full transcript.
    trace: list[RecordedCall] = Field(default_factory=list)

    @model_validator(mode="after")
    def _status_agrees_with_its_time_and_reason(self) -> "WorkflowExecutionDocument":
        if (self.status == "running") != (self.completed_at is None):
            raise ValueError("a run has no completed_at exactly while it is running")
        if (self.status in ("running", "success")) != (self.end_reason is None):
            raise ValueError("a run has an end_reason exactly when it neither runs nor succeeded")
        if self.end_reason is not None and (self.status == "skipped") != (
            self.end_reason in SKIP_END_REASONS
        ):
            raise ValueError("a skip reason belongs to a skipped run, and only to one")
        if (self.status == "stopped") != (self.end_reason is RunEndReason.STOPPED_BY_USER):
            raise ValueError("a run is stopped exactly when the user stopped it")
        if self.status == "skipped" and self.completed_at != self.started_at:
            raise ValueError("a skipped run never ran, so it ends when it started")
        return self


@dataclass(frozen=True)
class FireAttempt:
    """The one try of a fire a skipped run is recorded under: its workflow, execution id and occurrence."""

    workflow_id: str
    execution_id: str | None
    scheduled_for: datetime | None


class RunCompletion(TypedDict, total=False):
    """What a finished run adds to its record; an empty value leaves the stored one as it is."""

    end_reason: RunEndReason | None
    summary: str | None
    error_message: str | None
    conversation_id: str | None
    trace: list[RecordedCall] | None


class WorkflowExecutionUpdate(BaseModel):
    """Partial update for an execution — the completion fields."""

    model_config = ConfigDict(extra="forbid")

    status: WorkflowExecutionStatus | None = None
    completed_at: datetime | None = None
    summary: str | None = None
    error_message: str | None = None
    conversation_id: str | None = None
    trace: list[RecordedCall] | None = None
