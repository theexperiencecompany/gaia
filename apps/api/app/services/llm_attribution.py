"""Who a model call was for and what it was for, read from the run it was made in.

A call site names only its label. The user, the conversation and the job come from
the ambient run config every graph node and every ainvoke_llm call runs under, then from the
request's or task's wide event. A call neither explains is still recorded, as UNATTRIBUTED, and
logged as an error: a row with a gap is findable, a missing row is not.
"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final, Self

from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import ensure_config
from pydantic import BaseModel, ConfigDict

from app.constants.briefing import BRIEF_HEADING_CHECK_LABEL
from app.constants.browser import BROWSER_PAGE_CHECK_LABEL
from app.constants.chat import ConversationSource
from app.constants.llm import (
    AUDIO_TRANSCRIPTION_LABEL,
    HISTORY_FOLD_LABEL,
    IMAGE_GENERATION_LABEL,
    BackgroundCostChannel,
    CostChannel,
)
from app.constants.llm_ledger import (
    ARTIFACT_LABEL,
    ASKS_BACK_LABEL,
    DIGEST_LABEL,
    EMAIL_VERDICT_LABEL,
    EMBEDDING_LABEL,
    HIL_INSTEAD_LABEL,
    HIL_INTENT_LABEL,
    ONLY_ASKS_LABEL,
    REACTION_ACK_LABEL,
    SETS_LIMIT_LABEL,
    TRIGGER_GATE_LABEL,
    UNKNOWN_AGENT_NAME,
    LlmJob,
    LlmStep,
)
from app.constants.mail_groups import SAME_ANSWER_LABEL, SORT_LABEL
from app.constants.mail_threads import MAIL_THREAD_LABEL
from app.constants.meetings import MEETING_BRIEF_LABEL
from app.constants.task_work import DESK_REPORT_LABEL, DESK_SORT_LABEL
from app.constants.tasks import FROM_WHAT_IT_HAS_LABEL, REWRITE_LABEL
from app.models.agent_config import AgentConfigurable, StepTurnRef, agent_configurable
from app.services.analytics_service import AIFeature
from shared.py.wide_events import current_task_run_id, log

#: Built at runtime as ``f"memory:{operation}"``, so it cannot be an exact key.
_MEMORY_LABEL_PREFIX = "memory:"

#: ``SourceCategory.BG``, the category every non-interactive run falls into.
_BACKGROUND_SOURCE_CATEGORY = "bg"

#: The graph node tools run in. The one model call it makes outside ainvoke_llm is a digest.
_TOOL_NODE = "tools"

#: Labels whose call does something other than write or extract; every other known label is a ONE_SHOT.
_STEP_BY_LABEL: Final[dict[str, LlmStep]] = {
    HISTORY_FOLD_LABEL: LlmStep.FOLD,
    DIGEST_LABEL: LlmStep.DIGEST,
    EMBEDDING_LABEL: LlmStep.EMBEDDING,
    ARTIFACT_LABEL: LlmStep.ARTIFACT,
    IMAGE_GENERATION_LABEL: LlmStep.IMAGE,
    AUDIO_TRANSCRIPTION_LABEL: LlmStep.TRANSCRIPTION,
    "follow_up_actions": LlmStep.FOLLOW_UPS,
    **dict.fromkeys(AIFeature.VISION.labels, LlmStep.VISION),
    "file_image_summary": LlmStep.VISION,
    **dict.fromkeys(
        (
            *AIFeature.HIL.labels,
            *AIFeature.MODERATION.labels,
            BRIEF_HEADING_CHECK_LABEL,
            BROWSER_PAGE_CHECK_LABEL,
            EMAIL_VERDICT_LABEL,
            ASKS_BACK_LABEL,
            HIL_INSTEAD_LABEL,
            ONLY_ASKS_LABEL,
            SETS_LIMIT_LABEL,
            HIL_INTENT_LABEL,
            REACTION_ACK_LABEL,
            TRIGGER_GATE_LABEL,
        ),
        LlmStep.JUDGE,
    ),
}

#: Work that is its own job wherever it runs: a chat turn's memory extraction is memory spend.
_JOB_OF_FEATURE: Final[dict[AIFeature, LlmJob]] = {
    AIFeature.MEMORY: LlmJob.MEMORY,
    AIFeature.ONBOARDING: LlmJob.ONBOARDING,
    AIFeature.PROFILE: LlmJob.ONBOARDING,
    AIFeature.BRIEFING: LlmJob.BRIEF,
    AIFeature.EVENT_GATE: LlmJob.EVENT_GATE,
    AIFeature.INTEGRATION_INFERENCE: LlmJob.APP_SETUP,
    AIFeature.MODERATION: LlmJob.APP_SETUP,
    AIFeature.PROVIDER_SETUP: LlmJob.APP_SETUP,
}

#: A fixed job asks its questions outside any agent's run, so their label names the job.
_JOB_OF_LABEL: Final[dict[str, LlmJob]] = {
    MAIL_THREAD_LABEL: LlmJob.EMAIL_THREAD,
    DESK_SORT_LABEL: LlmJob.INBOX_DESK,
    DESK_REPORT_LABEL: LlmJob.INBOX_DESK,
    SORT_LABEL: LlmJob.INBOX_DESK,
    SAME_ANSWER_LABEL: LlmJob.INBOX_DESK,
    REWRITE_LABEL: LlmJob.TASK,
    FROM_WHAT_IT_HAS_LABEL: LlmJob.TASK,
    MEETING_BRIEF_LABEL: LlmJob.MEETING_PREP,
}

#: The job of a helper called outside any run; inside one, the run's own job wins.
_JOB_OUTSIDE_A_RUN: Final[dict[AIFeature, LlmJob]] = {
    AIFeature.TASK: LlmJob.TASK,
    AIFeature.EMBEDDING: LlmJob.SEARCH,
    **dict.fromkeys(
        (
            AIFeature.BROWSER,
            AIFeature.CHAT,
            AIFeature.FILE_EXTRACTION,
            AIFeature.FOLLOW_UPS,
            AIFeature.HIL,
            AIFeature.HISTORY_FOLD,
            AIFeature.IMAGE_GENERATION,
            AIFeature.RESEARCH,
            AIFeature.TELL,
            AIFeature.TITLE_GENERATION,
            AIFeature.VISION,
            AIFeature.VOICE_TRANSCRIPTION,
        ),
        LlmJob.CHAT,
    ),
}


@dataclass(frozen=True)
class CallSubject:
    """What the call site itself says about its call: its label, and whether it is an agent's own step."""

    label: str
    #: A model step of an agent graph, charged to the user's allowance; anything else is auxiliary.
    agent_step: bool = False


class _RunMetadata(BaseModel):
    """The run-metadata keys that say which call this is, stamped by ainvoke_llm or LangGraph."""

    model_config = ConfigDict(extra="ignore")

    llm_label: str | None = None
    #: Present only when ainvoke_llm made the call; absent on a call made on a bare client.
    llm_agent_step: bool | None = None
    langgraph_node: str | None = None
    langgraph_step: int | None = None


class _WideEventUser(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | None = None


class _WideEventAmbient(BaseModel):
    """The accumulated wide event, read for what an enclosing request or task says of its work."""

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)

    user: _WideEventUser | None = None
    user_id: str | None = None
    job_id: str | None = None
    task: str | None = None
    conversation_source: str | None = None


@dataclass(frozen=True)
class AmbientWorker:
    """The worker task a call runs inside; both None outside one."""

    job_id: str | None
    task_name: str | None


#: The config handed to the call being made, which LangChain does not make ambient itself.
_passed_config: ContextVar[RunnableConfig | None] = ContextVar("llm_call_config", default=None)

#: The configurable keys that say who a run is for and what it does, none of which picks a model.
_IDENTITY_KEYS: Final = (
    "user_id",
    "conversation_id",
    "thread_id",
    "root_request_id",
    "booked_request_id",
    "active_task_id",
    "conversation_source",
    "source_category",
    "conversation_step",
    "agent_name",
    "job",
)


@contextmanager
def calling_with(config: RunnableConfig | None) -> Generator[None]:
    """Let a call opened inside read the config its caller passed, whatever wrapped it on the way."""
    token = _passed_config.set(config)
    try:
        yield
    finally:
        _passed_config.reset(token)


@dataclass(frozen=True)
class EnclosingRun:
    """What surrounds a call as it is made: the config it was given, over the run it is made in."""

    configurable: AgentConfigurable
    metadata: _RunMetadata

    @classmethod
    def now(cls) -> Self:
        ambient: RunnableConfig = ensure_config()
        passed: RunnableConfig = _passed_config.get() or {}
        return cls(
            configurable=agent_configurable(
                {"configurable": with_enclosing_run(passed.get("configurable") or {})}
            ),
            metadata=_RunMetadata.model_validate(
                {**(ambient.get("metadata") or {}), **(passed.get("metadata") or {})}
            ),
        )


def with_enclosing_run(configurable: Mapping[str, object]) -> dict[str, object]:
    """Return configurable with the enclosing run's identity filled in where it names none.

    A helper called inside a run often passes a config of its own naming only the user, and
    LangChain replaces the ambient configurable whole with it.
    """
    ambient: RunnableConfig = ensure_config()
    enclosing: Mapping[str, object] = ambient.get("configurable") or {}
    kept = {key: enclosing[key] for key in _IDENTITY_KEYS if enclosing.get(key) is not None}
    return {**kept, **configurable}


@dataclass(frozen=True)
class CallRun:
    """The run a call was made in, as the ledger names it."""

    user_id: str | None
    conversation_id: str | None
    thread_id: str | None
    #: The run's own, which the per-request token ceiling counts by.
    root_request_id: str | None
    #: The one its calls are booked under: its own, unless it serves another request's work.
    booked_request_id: str | None
    channel: CostChannel | None
    cause_seq: int | None
    step_index: int | None
    provider: str | None


def _wide_event() -> _WideEventAmbient:
    return _WideEventAmbient.model_validate(log.get())


def ambient_worker() -> AmbientWorker:
    """Return the ARQ task the call runs inside, from its wide_task boundary."""
    event = _wide_event()
    return AmbientWorker(job_id=event.job_id or None, task_name=event.task or None)


def subject_of(run: EnclosingRun) -> CallSubject | None:
    """Return what the run says a chat-model call made in it is; None when nothing does.

    A call made on a bare client carries no stamp of ours; a digest is the one the tool node makes.
    """
    metadata = run.metadata
    if metadata.llm_agent_step is not None and metadata.llm_label:
        return CallSubject(metadata.llm_label, agent_step=metadata.llm_agent_step)
    if metadata.langgraph_node == _TOOL_NODE:
        return CallSubject(DIGEST_LABEL)
    return None


def agent_of(run: EnclosingRun) -> str:
    """Return the agent whose run it is, for a call that carries no label of its own."""
    configurable: AgentConfigurable = run.configurable
    return configurable.get("agent_name") or run.metadata.llm_label or UNKNOWN_AGENT_NAME


def call_run(run: EnclosingRun, *, background: bool, user_id: str | None = None) -> CallRun:
    """Name the run a call is made in; user_id wins where the call site holds one."""
    configurable: AgentConfigurable = run.configurable
    event = _wide_event()
    owner = (
        user_id
        or configurable.get("user_id")
        or (event.user.id if event.user else None)
        or event.user_id
    )
    return CallRun(
        user_id=str(owner) if owner else None,
        conversation_id=_named(configurable.get("conversation_id")),
        thread_id=_named(configurable.get("thread_id")),
        root_request_id=_named(configurable.get("root_request_id")),
        booked_request_id=_booked_request_id(configurable),
        channel=resolve_channel(configurable, background=background),
        cause_seq=resolve_cause_seq(configurable),
        step_index=run.metadata.langgraph_step,
        provider=_named(configurable.get("provider")),
    )


def _booked_request_id(configurable: AgentConfigurable) -> str | None:
    return _named(configurable.get("booked_request_id") or configurable.get("root_request_id"))


def _named(value: object) -> str | None:
    return str(value) if value else None


def feature_for_label(label: str) -> AIFeature:
    """Return which capability an auxiliary call served, from the label it carries."""
    if label.startswith(_MEMORY_LABEL_PREFIX):
        return AIFeature.MEMORY
    return AIFeature.for_label(label)


def job_of(subject: CallSubject | None, run: EnclosingRun) -> LlmJob:
    """Return the piece of work the call was made for: its label's own job, else the run's, else unattributed."""
    if subject is not None and (named := _JOB_OF_LABEL.get(subject.label)) is not None:
        return named
    feature = (
        AIFeature.UNATTRIBUTED
        if subject is None or subject.agent_step
        else feature_for_label(subject.label)
    )
    if (own := _JOB_OF_FEATURE.get(feature)) is not None:
        return own
    return _run_job(run.configurable) or _JOB_OUTSIDE_A_RUN.get(feature, LlmJob.UNATTRIBUTED)


def _run_job(configurable: AgentConfigurable) -> LlmJob | None:
    """Return the ambient run's job; a run stored before runs named theirs is read from what it works on."""
    if job := configurable.get("job"):
        # A queued or checkpointed run gives it back as plain text.
        return LlmJob(job)
    if configurable.get("active_task_id"):
        return LlmJob.TASK
    if configurable.get("conversation_id"):
        return LlmJob.CHAT
    return None


def step_of(subject: CallSubject | None, *, called_tools: bool = False) -> LlmStep:
    """Return what the call did inside its job; called_tools tells an agent's tool step from its reply."""
    if subject is None:
        return LlmStep.UNATTRIBUTED
    if subject.agent_step:
        return LlmStep.TOOL_STEP if called_tools else LlmStep.REPLY
    if (step := _STEP_BY_LABEL.get(subject.label)) is not None:
        return step
    known = feature_for_label(subject.label) is not AIFeature.UNATTRIBUTED
    return LlmStep.ONE_SHOT if known else LlmStep.UNATTRIBUTED


def resolve_cause_seq(configurable: AgentConfigurable) -> int | None:
    """Return the conversation log seq the run's chat step answers; None for a run outside a chat step."""
    step: StepTurnRef | None = configurable.get("conversation_step")
    return None if step is None else int(step["cause_through"])


def resolve_channel(
    configurable: AgentConfigurable, *, background: bool = False
) -> CostChannel | None:
    """Which surface originated this call, from the run's own configurable.

    conversation_source comes from the entry point, inherited by every child agent. A run
    with none books to a BackgroundCostChannel: TODO (a task's run), or
    SYSTEM when marked background. KNOWN GAP: voice reports "web".
    """
    source = configurable.get("conversation_source")
    if source:
        return ConversationSource(source)
    # Enclosing run's boundary, for calls with a bare config (an auxiliary
    # one-shot inside an executor run) — without it a user's web turn records
    # as "system", undercounting exactly where executor COGS-by-channel matters.
    ambient = _wide_event().conversation_source
    if ambient:
        return ConversationSource(ambient)
    # A fixed job calls outside any agent's run: only the task's run around it says whose it is.
    if configurable.get("active_task_id") or current_task_run_id():
        return BackgroundCostChannel.TODO
    if background or configurable.get("source_category") == _BACKGROUND_SOURCE_CATEGORY:
        return BackgroundCostChannel.SYSTEM
    return None
