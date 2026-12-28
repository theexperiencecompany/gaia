"""The shape of one agent run's ``config["configurable"]`` bag, and the typed
way to read it.

A leaf on purpose: it imports nothing from langchain, langgraph or the rest of
``app.models``, so reading a run's home timezone never drags langchain's agent
middleware (and the ~1.5 s ``transformers`` import behind it) along. ``app.models.agent_models`` re-exports everything here
under the same names, so consumers keep importing from there.

The one ``app.models`` import, ``presence_models``, is itself an import-free leaf.
"""

from collections.abc import Mapping
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, model_validator
from typing_extensions import TypedDict

from app.constants.chat import TemporaryChat
from app.constants.llm import LaneConfig, OpenRouterModelKwargs, OpenRouterReasoning
from app.constants.llm_ledger import LlmJob
from app.constants.log_tags import LogTag
from app.constants.notifications import ProactiveMessageClass
from app.constants.workflows import WorkflowDelivery
from app.models.legacy_delivery import LEGACY_RUN_NOTIFY_KEY, delivery_from_legacy_flag
from app.models.presence_models import PresenceSnapshot
from app.models.typed_answer import TypedAnswer
from app.utils.timezone import Timezone, TimezoneSource, ValidTimezone
from shared.py.analytics.catalog.attribution import Actor
from shared.py.analytics.context import AnalyticsContext, current_analytics_context
from shared.py.wide_events import log

#: All home_timezone_from_config needs of a run config: a string-keyed mapping
#: it reads configurable out of. Naming RunnableConfig here pulled langchain_core
#: into every importer. RunnableConfig is a TypedDict and satisfies this.
AgentRunConfig = Mapping[str, object]

#: langgraph.constants.CONF, spelled out. Importing it would pull langgraph
#: into this leaf and undo the whole point of the module; the key is part of
#: LangGraph's public config shape. tests/meta pins the two together.
CONFIGURABLE_KEY = "configurable"


#: The execution mode a run is in. ``background`` runs have no user waiting on
#: them, which is what suppresses HIL pauses and the executor wake-up path.
ExecutionMode = Literal["interactive", "background"]


class StepTurnRef(TypedDict):
    """The conversation step attempt a comms run belongs to, inherited by the work it dispatches."""

    #: The step claim's epoch; the run's own log writes are fenced on it.
    epoch: int
    #: The oldest log seq the attempt answers; a stop it asks for covers everything before it.
    batch_start: int
    #: The newest log seq the attempt answers; work it starts is caused through here. The run
    #: moves it, and answers, forward in place as later inputs join the attempt.
    cause_through: int
    #: The ids of the user messages the attempt answers.
    answers: list[str]
    #: Whether the attempt answers a request; one that only reports finished work starts none.
    asked: bool


#: Who said a line of the conversation: only the user's lines ever authorize.
Speaker = Literal["user", "assistant"]


class ConversationLine(TypedDict):
    """One line of the chat as the user lived it, in order: who said it, and what."""

    speaker: Speaker
    text: str


class AgentConfigurable(TypedDict, total=False):
    """Every key GAIA puts in a run's ``config["configurable"]`` — the whole agreement.

    This is the one place the bag is described. Anything an agent, tool,
    middleware or node expects to find in ``configurable`` is declared here, so
    a reader can answer "what is actually in this thing" without grepping, and
    ty rejects a subscript for a key nobody writes.

    ``total=False`` is the honest shape, not a shortcut. ``build_agent_config``
    is the main producer and fills nearly all of it, but several paths
    legitimately construct a partial bag — a bare ``{"thread_id": ...}`` to
    address a checkpoint, ``{"user_id": ...}`` for a one-off silent run, the
    queue's serializable subset — and every consumer already reads through
    ``.get()`` with a fallback.

    It stays a ``TypedDict`` over a plain dict (not a Pydantic model) because
    LangGraph owns the object at runtime: it merges its own keys in
    (``checkpoint_ns``, ``checkpoint_id``, ``__pregel_*``), passes it to
    ``llm.with_config(configurable=...)``, and checkpoints it. Declaring the
    GAIA-owned keys describes that bag without trying to own it — read
    :func:`agent_configurable` for how consumers get here from a
    ``RunnableConfig``.
    """

    # Stamped at the top level by build_agent_config and folded in here by
    # LangGraph's ensure_config before a node runs.
    agent_name: str

    # --- identity: who and which conversation ------------------------------
    #: LangGraph's checkpoint thread. For child agents this is the WRAPPED
    #: thread (``<integration>_executor_<conv>``), never the conversation id.
    thread_id: str
    #: The TRUE conversation id, established once by comms and inherited
    #: parent-overrides. HIL approvals, notifications and the executor queue
    #: key on this, never on ``thread_id``.
    conversation_id: str
    user_id: str | None
    email: str | None
    user_name: str | None
    #: IANA home zone, DST-aware. Read via ``home_timezone_from_config``.
    user_timezone: str | None
    #: The user's own recent turns, verbatim and oldest first. The HIL intent
    #: judge grounds gated calls against these, so they are never an agent's
    #: paraphrase of the request.
    user_messages: list[str] | None
    #: The chat before and including the live turn, in order, each line tagged with who
    #: said it: what the user saw and answered. Context for the HIL judge, where only the
    #: user's lines authorize; inherited like user_messages.
    recent_conversation: list[ConversationLine] | None
    #: The live turn's request, exactly as typed and NOT clipped (unlike
    #: ``user_messages``, which is capped per turn). Established once by comms
    #: and inherited parent-overrides. Absent for non-chat roots.
    user_request: str | None
    user_message_id: str
    #: The live turn's bot message id (a resumed HIL pause reconciles onto it). On an
    #: executor run, the message its frames render into and its background subagents fold into.
    bot_message_id: str
    #: The conversation runner's attempt id on a comms run it started; its pre-model hook
    #: drains that attempt's feed. Absent on every other run.
    comms_run: str
    #: The step attempt of a comms run the conversation runtime started, and of the
    #: executor it dispatched; absent on the legacy stream path.
    conversation_step: StepTurnRef
    #: Onboarding preferences / writing style, established once at a run tree's
    #: root and inherited unchanged by every child agent. Absent when the root
    #: had none; the context sections that read them degrade to no section.
    user_preferences: dict[str, Any] | None
    writing_style: dict[str, Any] | None
    #: One id for the WHOLE user turn, minted at the top-level
    #: ``build_agent_config`` call and inherited by every child agent, so the
    #: accounting middleware's token ceiling binds across the tree.
    root_request_id: str | None
    #: The log entry that asked for the run, which its calls are booked under in the ledger
    #: (services/conversation/request_booking.py). Never what the token ceiling or the loop guard
    #: counts by: the reply that delivers work must not be refused for what the work spent.
    booked_request_id: str | None
    #: The run tree's AnalyticsContext dump, acting as the agent: stamped at the
    #: root from what started the turn and inherited whole, so a queued or
    #: resumed run is still attributed to it. Read via run_analytics_context.
    analytics_context: dict[str, object]
    #: Where the user is: their per-surface last-seen stamps, captured once at the
    #: run tree's root (before this turn's own stamp) and inherited by every child.
    presence: PresenceSnapshot | None

    # --- model selection ----------------------------------------------------
    #: THE model selection, resolved once per turn and inherited verbatim.
    #: **This is the only model key GAIA code reads.**
    lane: LaneConfig
    #: LangChain's own binding keys, written from ``lane`` and read ONLY by
    #: LangChain's field resolution — the expansion, not the decision.
    provider: str
    model: str
    model_kwargs: OpenRouterModelKwargs
    reasoning: OpenRouterReasoning

    # --- run scope ----------------------------------------------------------
    #: The LlmJob the run's model calls are booked under, named once at the run tree's root.
    job: LlmJob | None
    selected_tool: str | None
    tool_category: str | None
    #: True for a run that may only read (a brief scout, a read-only replay): dispatch and the
    #: HIL gate refuse every tool whose effect is not READ (agents/tools/execute/effect.py).
    read_only: bool
    #: True for a run (and every agent under it) that may only read from the user's apps: the HIL
    #: gate refuses every app tool not classified read-only; GAIA's own tools still run.
    apps_read_only: bool
    #: What the user typed when a question of this run's was answered: theirs for this run, over
    #: its pauses and approvals, and for no later one.
    answered: TypedAnswer
    subagent_id: str | None
    #: Shared VFS session, held constant across the executor and the
    #: subagents it spawns so all resolve paths against one workspace.
    vfs_session_id: str | None
    #: OpenRouter sticky-routing key — the conversation id, pinned on every
    #: request so OpenRouter routes the whole conversation tree to the
    #: provider holding the warm prompt cache (see build_agent_config).
    session_id: str | None
    stream_id: str | None
    #: The execute call a proxied tool runs under: a tool that takes its own call id runs as it.
    execute_call_id: str | None
    active_todo_id: str | None
    #: Integrations the executor run this starts opens holding, set by whoever starts it. Read
    #: once, by prepare_executor_execution: no child run inherits it.
    integration_ids: list[str]
    execution_mode: ExecutionMode
    #: True for a comms turn that reports a todo or workflow run, which no one asked for in
    #: a chat. It has no exchange to continue, so it offers no follow-up suggestions.
    reports_automation: bool
    #: Set by the subagent runner on a run it drives in segments: the step limit
    #: ends a segment, not the run, so the model is never told it is out of steps.
    segmented: bool
    #: Set by the subagent runner on a stalled run's last call, which goes out with
    #: no tools so the run reports and ends.
    winding_down: bool
    #: The specific channel (``ConversationSource`` value) and its generalized
    #: category (``SourceCategory`` value).
    conversation_source: str | None
    source_category: str
    #: The grant of the connected app that opened the run's conversation (ask_gaia): every turn
    #: and run there serves the app's asks, held to its exposure. Inherited by every child run.
    connected_app_grant_id: str | None
    #: Set on every run of a temporary chat: nothing of it is learned or traced, and this says
    #: whether it may read the user's memories. Inherited by every child run.
    temporary: TemporaryChat | None
    #: The user's resolved plan tier, stamped by ``resolve_lane`` and inherited
    #: by children; the budget wall reads it to avoid a Redis lookup, and
    #: derives the tier from the cached plan itself when absent.
    plan_type: str

    # --- workflow context (must survive queueing) ---------------------------
    workflow_id: str
    workflow_title: str
    workflow_delivery: WorkflowDelivery
    #: URGENT when the trigger gate let this workflow run through the user's quiet hours.
    workflow_message_class: ProactiveMessageClass
    #: A playbook replay stopped partway and the agent is finishing it: the
    #: replay's own record of what already ran, carried verbatim to the
    #: executor since comms can't be trusted to transcribe it into its task.
    playbook_fallback: str | None
    #: The run resumes after the user approved its step: the ticket that redeems it,
    #: carried verbatim to the executor for the same reason.
    approval_ticket: str | None

    # --- tracing ------------------------------------------------------------
    #: Stashed here so child agents spawned via ``asyncio.create_task`` re-emit
    #: the same trace from their own ``build_agent_config`` call.
    langfuse_trace_id: str
    langfuse_tags: list[str]

    # --- internal flags -----------------------------------------------------
    #: DEV-ONLY: the DEV_MODEL_OPTIONS key picked for the executor in the dev
    #: model switcher, since the executor builds its own configurable.
    dev_executor_model: str

    #: The task an executor run carries out. LangGraph keeps it with every checkpoint the run
    #: writes, which is how a continuation knows the thread took the task (thread_took_task).
    executor_task_id: str


def agent_configurable(config: AgentRunConfig | None) -> AgentConfigurable:
    """The GAIA-owned keys of a run's ``configurable``, typed.

    The single way to READ a ``configurable``. Every consumer used to inline
    ``config.get("configurable", {}).get(key)``, which yields ``Any`` and so
    checks neither the key nor the value type.

    A ``cast`` rather than a validation step: the dict is built by
    ``build_agent_config`` as an :class:`AgentConfigurable` and is correct by
    construction (Type Safety item 12). LangGraph's own runtime keys ride along
    in the same dict and are simply not part of this view.

    Reads only. The ``or {}`` means a config with no ``configurable`` yields a
    throwaway dict, so a write through it would be silently dropped — the few
    sites that mutate a live bag index ``config["configurable"]`` directly and
    keep today's ``KeyError`` when it is absent.
    """
    return cast(AgentConfigurable, (config or {}).get(CONFIGURABLE_KEY) or {})


class AgentConfigurableView(BaseModel):
    """The GAIA-owned keys of a ``configurable``, parsed once for attribute reads.

    :class:`AgentConfigurable` describes the live bag LangGraph owns; this is
    how a consumer READS it, instead of guessing at string keys. Every field is
    optional because the bag may be partial (see ``AgentConfigurable``); the two
    workflow defaults match what ``build_agent_config`` writes for a workflow
    run. ``model_fields_set`` still tells an absent key from one carried as
    ``None`` where that matters (``session_id`` inheritance).
    """

    model_config = ConfigDict(extra="ignore")

    thread_id: str | None = None
    conversation_id: str | None = None
    session_id: str | None = None
    user_id: str | None = None
    email: str | None = None
    user_name: str | None = None
    user_timezone: ValidTimezone | None = None
    user_messages: list[str] | None = None
    recent_conversation: list[ConversationLine] | None = None
    user_request: str | None = None
    user_preferences: dict[str, object] | None = None
    writing_style: dict[str, object] | None = None
    root_request_id: str | None = None
    booked_request_id: str | None = None
    analytics_context: AnalyticsContext | None = None
    presence: PresenceSnapshot | None = None
    lane: LaneConfig | None = None
    #: LangChain's binding key — logged, never used to pick a model (read ``lane``).
    model: str | None = None
    job: LlmJob | None = None
    selected_tool: str | None = None
    tool_category: str | None = None
    subagent_id: str | None = None
    vfs_session_id: str | None = None
    stream_id: str | None = None
    execute_call_id: str | None = None
    active_todo_id: str | None = None
    execution_mode: ExecutionMode | None = None
    conversation_source: str | None = None
    source_category: str | None = None
    connected_app_grant_id: str | None = None
    temporary: TemporaryChat | None = None
    plan_type: str | None = None
    workflow_id: str | None = None
    apps_read_only: bool = False
    answered: TypedAnswer | None = None
    reports_automation: bool = False
    workflow_title: str = ""
    workflow_delivery: WorkflowDelivery = WorkflowDelivery.NOW
    workflow_message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE
    langfuse_trace_id: str | None = None
    langfuse_tags: list[str] | None = None

    @model_validator(mode="before")
    @classmethod
    def _legacy_notify_flag_is_a_delivery(cls, data: object) -> object:
        """Map the old notify flag a bag checkpointed or queued before delivery modes carries."""
        return delivery_from_legacy_flag(
            data, flag_key=LEGACY_RUN_NOTIFY_KEY, delivery_key="workflow_delivery"
        )


def read_agent_configurable(config: AgentRunConfig | None) -> AgentConfigurableView:
    """Return agent_configurable, parsed into AgentConfigurableView."""
    return AgentConfigurableView.model_validate(agent_configurable(config))


def run_analytics_context(configurable: AgentConfigurable) -> AnalyticsContext:
    """Return the analytics context an agent run acts in.

    A configurable from before the stamp existed (a stored queue item or HIL
    record) falls back to the bound context, acting as the agent.
    """
    stamped = AgentConfigurableView.model_validate(configurable).analytics_context
    return stamped or current_analytics_context().acting_as(Actor.AGENT)


class ComposioAccountSelection(BaseModel):
    """The connected account one tool call acts as, chosen at dispatch."""

    toolkit: str
    connected_account_id: str


class RunMetadata(BaseModel):
    """The GAIA keys of a run config's metadata; user_id names the caller."""

    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None
    conversation_id: str | None = None
    composio_account: ComposioAccountSelection | None = None


class _RunConfigMetadataView(BaseModel):
    """The metadata half of a run config, parsed once."""

    model_config = ConfigDict(extra="ignore")

    metadata: RunMetadata | None = None


def read_run_metadata(config: AgentRunConfig | None) -> RunMetadata:
    """Return a run config's metadata, parsed; empty when the config carries none."""
    return _RunConfigMetadataView.model_validate(config or {}).metadata or RunMetadata()


class RunUserMissingError(ValueError):
    """Raised when a run config names no user: build_agent_config always sets one, so it is a wiring bug."""


def get_user_id(config: AgentRunConfig | None) -> str:
    """Return the user a run acts for, from configurable then metadata; RunUserMissingError when neither names one."""
    user_id = read_agent_configurable(config).user_id or read_run_metadata(config).user_id
    if not user_id:
        raise RunUserMissingError("user_id not found in RunnableConfig")
    return user_id


def get_session_id(config: AgentRunConfig | None) -> str | None:
    """Return the workspace session a run reads and writes; None when the config names none.

    vfs_session_id wins: subagent_runner pins it to the parent conversation, while
    thread_id there is the executor_<conv> wrapper that would split the session dir.
    """
    configurable = read_agent_configurable(config)
    return (
        configurable.vfs_session_id
        or configurable.conversation_id
        or read_run_metadata(config).conversation_id
        or configurable.thread_id
    )


class ExecutorRunItem(TypedDict, total=False):
    """The serialized run context stored between an executor turn and its re-dispatch.

    Written by build_run_item into the Redis queue; read back by prepare_run_from_item.
    total=False: every read supplies a default.
    """

    task: str
    task_id: str | None
    configurable: AgentConfigurable
    conversation_id: str
    user_message_id: str | None
    # Original live turn's bot message id. Read back into ExecutorRun.
    bot_message_id: str | None
    # Workflow execution the run belongs to. It lives only on the workflow task's
    # wide event, and a queue pop rebuilds the run elsewhere, so the
    # item is the only carrier across; read into ExecutorRun for attribution.
    workflow_execution_id: str | None
    # ISO dispatch time (RunIdentity.dispatched_at), so a rebuilt run keeps it.
    dispatched_at: str
    # True for a continuation: the run resumes its checkpoint instead of starting from task.
    resumes: bool
    # The paused run's stream, whose hold on the conversation the continuation takes over.
    paused_stream_id: str | None


def home_timezone_from_config(config: AgentRunConfig) -> Timezone:
    """Home timezone from a LangGraph configurable (agent runs).

    The agent config carries a ±HH:MM user_timezone set at run assembly.
    Falls back to UTC with a loud warning — the silent-UTC drift that fires
    scheduled work at the wrong hour.
    """
    raw = read_agent_configurable(config).user_timezone
    if raw:
        log.set(timezone_source=TimezoneSource.AGENT_CONFIG.value, user_timezone=raw)
        return Timezone.parse_strict(raw)
    log.set(timezone_source=TimezoneSource.FALLBACK_UTC.value, user_timezone="+00:00")
    log.warning(
        f"{LogTag.STARTUP} home_timezone_from_config: no user_timezone in config; using UTC"
    )
    return Timezone.utc()
