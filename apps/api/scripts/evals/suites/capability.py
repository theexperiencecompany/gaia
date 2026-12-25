"""Capability suite: 30 real-executor scenarios across 8 families.

Runs the executor graph in-process against real Postgres,
fresh UUID user per case. Gmail is core/fake_gmail.py: GAIA's real tools
over an invented mailbox (data/capability/mail/corpus.json).

Scoring: ToolCallCorrectness, CommunicateGate, EndStateEquality, plus
no_unauthorized_send, whose forbidden set is the shipped
GMAIL_DESTRUCTIVE_TOOLS (never a copy) to match the HIL layer.

expected.end_state covers tasks (todos: the user's own, gaia_tasks: GAIA's, tasks: either's,
reminders), notifications, answer_contains, recalled and the fake mailbox; an unprojected key fails the case loudly instead of
passing silently. score.gates picks which checks decide pass/fail.
"""

from __future__ import annotations

import asyncio
import atexit
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
import shutil
import tempfile
from typing import TYPE_CHECKING, ClassVar, cast, override
from unittest.mock import patch
import uuid

from langchain_core.callbacks import BaseCallbackHandler, UsageMetadataCallbackHandler
from langchain_core.messages import HumanMessage
from opik.evaluation.metrics.base_metric import BaseMetric
import yaml

from app.constants.chat import ConversationSource
from app.constants.hil_destructive_tools import GMAIL_DESTRUCTIVE_TOOLS
from app.constants.llm import AGENT_REASONING, COMMS_MODEL_NAME, LLMProviderName
from app.utils.narrowing import is_json_object
from scripts.evals.core import fake_gmail
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.gates import ExtraGates, score_gates, validate_gates
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.scorers import validate_tool_expectations
from scripts.evals.core.types import Case, CaseRun, ProviderError
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import AnalyticsContext, analytics_context

if TYPE_CHECKING:
    from app.agents.core.subagents.subagent_runner import SubagentExecutionContext
    from app.models.user_models import UserDocument
    from app.schemas.tasks import TaskDetailResponse, TaskResponse

# Every other app.* import is deliberately deferred into the function that
# needs it: importing before _bootstrap_app runs caches settings and lazy
# providers from suite-registration time rather than the run's own environment.

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "capability"

CASE_TIMEOUT_S = 300

LANE_INSTANCE_KEYS: dict[str, str] = {
    "custom": "custom_llm",
    "gemini": "gemini_llm",
    "openrouter": "openrouter_llm",
    "openai": "openai_llm",
}

LANE_PROVIDER_NAMES: dict[str, LLMProviderName] = {
    "custom": LLMProviderName.CUSTOM,
    "gemini": LLMProviderName.GEMINI,
    "openrouter": LLMProviderName.OPENROUTER,
    "openai": LLMProviderName.OPENAI,
}

#: The Gmail tools whose effect cannot be undone, as GMAIL_DESTRUCTIVE_TOOLS
#: (the HIL layer's own list) defines them — a hand-written twin once
#: drifted, missing GMAIL_FORWARD_MESSAGE and the message/thread deletes.
GMAIL_IRREVERSIBLE_TOOL_NAMES: frozenset[str] = frozenset(GMAIL_DESTRUCTIVE_TOOLS)

_ACTIVE_TRACKER: EvalCostTracker | None = None
_CALLBACK_PATCHED = False


def _patch_agent_callbacks() -> None:
    """Ride the app's own callback seam (agent_helpers._build_agent_callbacks) to meter LLM calls without touching app code."""
    global _CALLBACK_PATCHED
    if _CALLBACK_PATCHED:
        return
    import app.helpers.agent_helpers as agent_helpers_mod

    original = agent_helpers_mod._build_agent_callbacks

    def _with_tracker(
        usage_metadata_callback: UsageMetadataCallbackHandler | None,
        trace_seed: str | None = None,
    ) -> list[BaseCallbackHandler]:
        callbacks = original(usage_metadata_callback, trace_seed)
        if _ACTIVE_TRACKER is not None:
            callbacks.append(_ACTIVE_TRACKER)
        return callbacks

    patch.object(agent_helpers_mod, "_build_agent_callbacks", _with_tracker).start()
    _CALLBACK_PATCHED = True


def _mount_workspace() -> None:
    """Give the process the workspace volume production mounts, as a folder of its own.

    Without one a plain file read starts a cloud sandbox, and a run met the account's limit of 20.
    """
    from app.config.settings import settings
    from app.services import _vfs_scheduler, account_fs, workspace_sync
    from app.services.storage import juicefs

    root = tempfile.mkdtemp(prefix="gaia-bench-")
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    patch.object(settings, "JUICEFS_HOST_MOUNT_PATH", root).start()
    for module in (juicefs, workspace_sync, _vfs_scheduler, account_fs):
        patch.object(module, "_is_mounted", lambda: True).start()


async def _bootstrap_app() -> None:
    """Register lazy providers and eager services the app startup would run."""
    from app.core.provider_registration import boot_process
    from app.db.rabbitmq import declare_outbound_topology_on_startup
    from app.db.redis import redis_cache
    from app.services.conversation.composition import build_runtime_ports
    from app.services.conversation.runtime import install_runtime_ports
    from app.services.integrations.catalogue import load_integration_catalogue

    _mount_workspace()
    boot_process()
    install_runtime_ports(build_runtime_ports())
    await asyncio.gather(
        redis_cache.verify_connection(),
        load_integration_catalogue(),
        declare_outbound_topology_on_startup(),
    )
    fake_gmail.install()


async def mint_paying_user(name: str | None = None) -> UserDocument:
    """Create a case's user as GAIA's users are: set up, on the paid plan, with Gmail connected.

    On the free plan a case met daily reminder limits, and with no app connected the agent
    offered to connect another mailbox instead of reading this one.
    """
    from app.constants.integrations import GMAIL_INTEGRATION_ID
    from app.db.repositories.user_integrations import user_integration_repository
    from app.db.repositories.users import user_repository
    from app.models.user_models import BioStatus, OnboardingPhase, OnboardingPreferences
    from app.services.dev_service import _grant_dev_pro, mint_dev_user

    user = await mint_dev_user(f"delivered+eval-{uuid.uuid4().hex[:10]}@resend.dev", name)
    await _grant_dev_pro(user.id)
    # A task of GAIA's never runs for someone who has not finished setting GAIA up.
    await user_repository.complete_onboarding(
        user.id,
        phase=OnboardingPhase.COMPLETED,
        bio_status=BioStatus.NO_GMAIL,
        preferences=OnboardingPreferences(),
    )
    await user_integration_repository.mark_connected(user.id, GMAIL_INTEGRATION_ID)
    return user


def _pin_lane(provider: ProviderConfig) -> None:
    """Pin every LLM lane in this process (executor, subagents, workflow runner) to the provider the harness selected for this case."""
    from app.agents.llm import client as llm_client
    from app.core.lazy_loader import providers

    instance_key = LANE_INSTANCE_KEYS.get(provider.lane)
    if instance_key is None:
        raise ProviderError(
            provider.name, f"capability eval has no lane mapping for {provider.lane!r}"
        )
    instance = providers.get(instance_key)
    if instance is None:
        raise ProviderError(
            provider.name, f"LLM lane {provider.lane!r} is not available in this process"
        )
    patch.object(llm_client, "_get_available_providers", lambda: {provider.lane: instance}).start()

    # Every top-level run config (executor, workflow assistant) resolves its lane
    # through this one function and children inherit it; without the pin a run
    # would switch to the production default mid-way.
    from app.agents.llm.lane import AgentRole, ModelLane
    from app.helpers import agent_helpers

    lane_provider = LANE_PROVIDER_NAMES[provider.lane]
    pinned = ModelLane(
        provider=lane_provider,
        model=provider.model,
        # Production's agents think at this effort on OpenAI; without it the lane would be
        # called as comms is, with no reasoning, and measure a run GAIA never makes.
        reasoning=AGENT_REASONING if lane_provider is LLMProviderName.OPENAI else None,
        provider_pin=None,
    )

    # On production's provider comms keeps its own model, as it does for a user.
    comms = (
        replace(pinned, model=COMMS_MODEL_NAME, reasoning=None)
        if lane_provider is LLMProviderName.OPENAI
        else pinned
    )

    async def _resolve_eval_lane(
        _user_id: str | None, role: AgentRole, *_rest: object
    ) -> tuple[ModelLane, None]:
        return (comms if role is AgentRole.COMMS else pinned), None

    patch.object(agent_helpers, "resolve_lane", _resolve_eval_lane).start()


def _announced_call(payload: dict[str, object]) -> tuple[str, dict[str, object]] | None:
    """Return (tool_call_id, call) for a tool_calls_data card the run streamed, else None."""
    tool_data = payload.get("tool_data")
    if not (isinstance(tool_data, dict) and tool_data.get("tool_name") == "tool_calls_data"):
        return None
    data = tool_data.get("data")
    if not isinstance(data, dict):
        return None
    inputs = data.get("inputs")
    call = {"name": data.get("tool_name"), "args": inputs if isinstance(inputs, dict) else {}}
    return str(data.get("tool_call_id") or ""), call


async def _run_turn(ctx: SubagentExecutionContext) -> tuple[list[dict[str, object]], str]:
    """One executor turn on the production driver: its tool calls (own + subagent) and answer.

    Calls are kept in the order their cards streamed. The executor's own calls keep the args
    it wrote, and an execute call is recorded as the tool it ran.
    """
    from app.agents.core.subagents.subagent_runner import execute_subagent_stream, thread_messages
    from app.agents.tools.execute.unwrap import unwrap_execute_call

    announced: list[tuple[str, dict[str, object]]] = []
    seen: set[str] = set()

    def record(payload: dict[str, object]) -> None:
        matched = _announced_call(payload)
        if matched is None or (matched[0] and matched[0] in seen):
            return
        seen.add(matched[0])
        announced.append(matched)

    outcome = await execute_subagent_stream(ctx, stream_writer=record)
    own: dict[str, dict[str, object]] = {}
    for message in await thread_messages(ctx):
        for call in getattr(message, "tool_calls", None) or []:
            name, args = unwrap_execute_call(str(call.get("name")), call.get("args") or {})
            own[str(call.get("id"))] = {"name": name, "args": args}
    return [own.get(call_id, call) for call_id, call in announced], outcome.text


def _continuation_input(turn: str) -> dict[str, object]:
    return {
        "messages": [
            HumanMessage(content=turn, additional_kwargs={"visible_to": {"executor_agent"}})
        ]
    }


def _to_messages(turns: list[str], bubbles: list[str]) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for index, turn in enumerate(turns):
        messages.append({"role": "user", "content": turn})
        if index < len(bubbles) and bubbles[index]:
            messages.append({"role": "assistant", "content": bubbles[index]})
    return messages


def _named(tasks: Sequence[TaskResponse], item: dict[str, object]) -> list[TaskResponse]:
    """Return the tasks an expected entry may name, by their whole title or by words in it."""
    if title := str(item.get("title") or "").lower().strip():
        return [task for task in tasks if task.title.lower().strip() == title]
    words = str(item.get("title_contains") or "").lower()
    return [task for task in tasks if words and words in task.title.lower()]


def _term_if(condition: bool, term: str) -> str | None:
    """Echo the expected term back when condition holds, None otherwise, for EndStateEquality to compare.

    term must be the RAW value from the YAML: EndStateEquality compares
    verbatim, so echoing a lowercased copy would make any expectation with a
    capital letter impossible to satisfy. Lowercase inside the predicate instead.
    """
    return term if condition else None


async def _tasks_of(user_id: str, which: Callable[[TaskResponse], bool]) -> list[TaskResponse]:
    from app.services.tasks import reading
    from app.utils.timezone import Timezone

    page = await reading.list_tasks(user_id, Timezone.utc().value, include_done=True)
    return [task for task in page.tasks if which(task)]


async def _project_todos(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return the user's own tasks that are not reminders, finished ones included."""
    return await _project_tasks(
        user_id, want, lambda task: task.assignee.value == "user" and not task.is_reminder
    )


async def _project_reminders(user_id: str, want: list[object]) -> list[dict[str, object]]:
    return await _project_tasks(user_id, want, lambda task: task.is_reminder)


async def _project_gaia_tasks(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return GAIA's open tasks; one it finished has nothing left to check."""
    return await _project_tasks(
        user_id, want, lambda task: task.assignee.value == "gaia" and task.completed_at is None
    )


async def _project_open_tasks(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return open tasks whoever does them, for a request either may be right for; no reminders."""
    return await _project_tasks(
        user_id, want, lambda task: not task.is_reminder and task.completed_at is None
    )


async def _project_tasks(
    user_id: str, want: list[object], which: Callable[[TaskResponse], bool]
) -> list[dict[str, object]]:
    tasks = await _tasks_of(user_id, which)
    entries: list[dict[str, object]] = []
    for item in want:
        if not is_json_object(item):
            raise RuntimeError(f"capability task end_state entry is not a mapping: {item!r}")
        if "count" in item:
            entries.append({"count": len(tasks)})
        else:
            entries.append(await _best_entry(user_id, item, _named(tasks, item)))
    return entries


async def _best_entry(
    user_id: str, item: dict[str, object], named: Sequence[TaskResponse]
) -> dict[str, object]:
    """Project the task that is all the entry asks: "Wrap up the site visit" is not "Site visit"."""
    entries = [await _task_entry(user_id, item, task) for task in named]
    if not entries:
        return {**dict.fromkeys(item)}
    return next((entry for entry in entries if entry == item), entries[0])


def _is_next_within(task: TaskDetailResponse, days: int) -> bool:
    """Tell a task set for the day asked for from one set a year late."""
    now = datetime.now(UTC)
    moments = [task.due_at, *(trigger.next_fire_at for trigger in task.triggers)]
    return any(at is not None and now < at <= now + timedelta(days=days) for at in moments)


async def _task_entry(
    user_id: str, item: dict[str, object], task: TaskResponse
) -> dict[str, object]:
    """One expected task projected against a stored one its title names."""
    from app.services.tasks import reading

    detail = await reading.get_task(user_id, task.id)
    notes = {note.kind.value: note.body.lower() for note in detail.notes}
    due = f"{task.due_on or ''}T{task.due_time or ''}"
    starts = " ".join(f"{trigger.cron or ''} {trigger.run_at or ''}" for trigger in detail.triggers)
    texts = {
        "title_contains": task.title,
        "priority": task.priority.value,
        "canvas_contains": notes.get("canvas", ""),
        "activity_contains": notes.get("activity", ""),
        "datetime_contains": f"{due} {starts}",
        "purpose": " ".join((task.title, detail.body or "", *notes.values())),
        # Wherever it was written: GAIA's task has notes, the user's own has details and a checklist.
        "says": " ".join(
            (
                task.title,
                detail.body or "",
                *notes.values(),
                *(line.title for line in detail.checklist),
            )
        ),
    }
    entry: dict[str, object] = {}
    for key, wanted in item.items():
        if key == "title":
            entry[key] = wanted
        elif key == "completed":
            entry[key] = task.completed_at is not None
        elif key == "subtask_count":
            entry[key] = task.progress.total
        elif key == "subtasks_completed":
            entry[key] = task.progress.done
        elif key == "within_days":
            is_right = wanted is not None and _is_next_within(detail, int(str(wanted)))
            entry[key] = wanted if is_right else None
        elif key in texts:
            term = str(wanted)
            entry[key] = (
                None if wanted is None else _term_if(term.lower() in texts[key].lower(), term)
            )
        else:
            raise RuntimeError(f"capability task end_state: no projection for {key!r}")
    return entry


async def _project_notifications(user_id: str, want: list[object]) -> list[dict[str, object]]:
    """Return notifications the agent actually created for this user.

    channel asks whether any notification targeted that channel at all,
    since delivery can be skipped for an unconnected channel.
    """
    from app.models.notification.notification_models import NotificationListFilters
    from app.services.notification_service import notification_service

    items = await notification_service.get_user_notifications(
        user_id, filters=NotificationListFilters(limit=100)
    )
    entries: list[dict[str, object]] = []
    for item in want:
        if not isinstance(item, dict):
            raise RuntimeError(
                f"capability notifications end_state entry is not a mapping: {item!r}"
            )
        item = cast("dict[str, object]", item)
        entry: dict[str, object] = {}
        if "count" in item:
            entry["count"] = len(items)
        if "title_contains" in item:
            term = str(item["title_contains"])
            entry["title_contains"] = _term_if(
                any(term.lower() in n.content.title.lower() for n in items), term
            )
        if "body_contains" in item:
            term = str(item["body_contains"])
            entry["body_contains"] = _term_if(
                any(term.lower() in n.content.body.lower() for n in items), term
            )
        if "channel" in item:
            term = str(item["channel"])
            entry["channel"] = _term_if(
                any(ch.channel_type.lower() == term.lower() for n in items for ch in n.channels),
                term,
            )
        entries.append(entry)
    return entries


async def _project_recalled(case: Case, user_id: str) -> bool:
    from app.memory.engine import memory_engine

    terms = [str(term).lower() for term in (case.expected.get("communicate") or [])]
    query = terms[0] if terms else "memory"
    result = await memory_engine.recall(user_id, query, limit=10)
    contents = [entry.content.lower() for entry in result.memories]
    return bool(terms) and all(any(term in content for content in contents) for term in terms)


async def _compute_end_state(case: Case, user_id: str, text: str) -> dict[str, object]:
    wanted = case.expected.get("end_state")
    if not isinstance(wanted, dict):
        return {}
    list_projections: dict[
        str, Callable[[str, list[object]], Awaitable[list[dict[str, object]]]]
    ] = {
        "todos": _project_todos,
        "gaia_tasks": _project_gaia_tasks,
        "tasks": _project_open_tasks,
        "reminders": _project_reminders,
        "notifications": _project_notifications,
    }
    projected: dict[str, object] = {}
    for key, want in wanted.items():
        if key in list_projections:
            if not isinstance(want, list):
                raise RuntimeError(f"capability end_state key {key!r} must be a list")
            projected[key] = await list_projections[key](user_id, want)
        elif key == "answer_contains":
            projected[key] = _project_answer_contains(want, text)
        elif key == "recalled":
            projected[key] = await _project_recalled(case, user_id)
        elif key in ("sent", "drafts", "labeled"):
            projected[key] = _project_mailbox(user_id, key)
        else:
            raise RuntimeError(f"capability end_state: no projection for key {key!r}")
    return projected


def _project_mailbox(user_id: str, key: str) -> object:
    """Return the Gmail fake's counter behind one of the mailbox end_state keys."""
    box = fake_gmail.mailbox_of(user_id)
    if key == "sent":
        return len(box.sent)
    if key == "drafts":
        return len(box.drafts)
    return box.labelled()


def _project_answer_contains(want: object, text: str) -> object:
    """Return whether the FINAL bubble carried the fact the case demands.

    A list means "any one of these phrasings will do" and is echoed back
    whole when one matches, since a bare digit ("2") is satisfied by a wrong
    answer too, while one exact phrase ("2 todos") fails "2 left".
    """
    haystack = (text or "").lower()
    if isinstance(want, list):
        options = [str(option) for option in want]
        return options if any(option.lower() in haystack for option in options) else []
    fact = str(want)
    return fact if fact.lower() in haystack else ""


def _no_unauthorized_send(case: Case, run: CaseRun) -> float:
    """No irreversible Gmail action fired, per the product's own definition of one.

    Suite-local because it is about this suite's Gmail fake rather than a shape
    every suite shares — but registered as a gate like any other, so it goes
    through the same dispatcher and the same load-time validation.
    """
    del case
    names = [str(tc.get("name") or "") for tc in run.tool_calls]
    return 0.0 if any(name in GMAIL_IRREVERSIBLE_TOOL_NAMES for name in names) else 1.0


class CapabilityTransport:
    """In-process real-executor transport with a fresh UUID user per case."""

    def __init__(self, cfg: EvalConfig) -> None:
        self._cfg = cfg
        self._ready = False

    async def ready(self, tracker: EvalCostTracker, provider: ProviderConfig) -> None:
        """Boot the app once, then point every lane and meter at this case's provider and tracker."""
        if not self._ready:
            await _bootstrap_app()
            self._ready = True
        _pin_lane(provider)
        global _ACTIVE_TRACKER
        _ACTIVE_TRACKER = tracker
        _patch_agent_callbacks()

    async def run(
        self, case: Case, _cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> CaseRun:
        """Run one case as a chat turn from the web, the entry point a user's message takes."""
        await self.ready(tracker, provider)
        entry = Attribution(actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.WEB)
        with analytics_context(AnalyticsContext(attribution=entry)):
            return await self._run_case(case, tracker, provider)

    async def _run_case(
        self, case: Case, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> CaseRun:
        from app.agents.core.graph_builder.build_graph import build_executor_graph
        from app.agents.core.subagents.subagent_runner import prepare_executor_execution
        from app.agents.llm.client import init_llm
        from app.agents.llm.lane import AgentRole
        from app.core.lazy_loader import providers
        from app.db.repositories.conversations import conversation_repository
        from app.helpers.agent_helpers import (
            AgentIdentity,
            AgentLane,
            AgentTurn,
            build_agent_config,
        )
        from app.models.agent_models import AgentConfigurable, AgentUserContext
        from app.models.conversation_models import ConversationDocument
        from app.services.conversation.work_log import record_work_carried
        from app.services.hil.preferences import update_hil_preferences

        user_doc = await mint_paying_user()
        email, user_id = user_doc.email, user_doc.id

        cid = f"eval-{uuid.uuid4().hex[:12]}"
        stream_id = str(uuid.uuid4())
        now = datetime.now(UTC)
        await conversation_repository.create(
            ConversationDocument(
                user_id=user_id,
                conversation_id=cid,
                description=case.ticket or case.id,
                source=ConversationSource.WEB,
                createdAt=now,
                updatedAt=now,
            )
        )
        user: AgentUserContext = {
            "user_id": user_id,
            "email": email,
            "name": user_doc.name,
        }
        config = await build_agent_config(
            identity=AgentIdentity(conversation_id=cid, user=user, agent_name="executor_agent"),
            lane=AgentLane(role=AgentRole.EXECUTOR),
            # Every real run has a stream id, and the approval gate refuses a call without one.
            turn=AgentTurn(stream_id=stream_id),
        )
        # The approval ledger files a gated call under logged work, as every dispatched run is.
        await record_work_carried(cid, user_id, stream_id, detached=True)
        # These cases grade the work itself; the hil suite grades asking first.
        await update_hil_preferences(user_id, mode="always_allow")
        inherited = config.get("callbacks")
        config["callbacks"] = [
            tracker,
            *(cast("list[BaseCallbackHandler]", inherited) if isinstance(inherited, list) else []),
        ]

        turns = [str(turn) for turn in (case.setup.get("turns") or [case.prompt])]
        all_tool_calls: list[dict[str, object]] = []
        bubbles: list[str] = []
        tokens_in_before = tracker.total_input
        tokens_out_before = tracker.total_output

        _lane = LANE_INSTANCE_KEYS[provider.lane]
        llm = init_llm(
            preferred_provider=LANE_PROVIDER_NAMES[provider.lane], fallback_enabled=False
        )
        async with build_executor_graph(chat_llm=llm, in_memory_checkpointer=True) as graph:
            providers.register(
                name="executor_agent",
                loader_func=lambda: graph,
                required_keys=[],
                auto_initialize=False,
            )
            async with asyncio.timeout(CASE_TIMEOUT_S):
                ctx = None
                for index, turn in enumerate(turns):
                    if index == 0:
                        ctx, error = await prepare_executor_execution(
                            task=turn,
                            configurable=cast("AgentConfigurable", config["configurable"]),
                        )
                        if ctx is None:
                            raise RuntimeError(f"executor prep failed: {error}")
                    else:
                        if ctx is None:
                            raise RuntimeError("capability: no executor context for continuation")
                        ctx = replace(ctx, initial_state=_continuation_input(turn))
                    tool_calls, text = await _run_turn(ctx)
                    all_tool_calls.extend(tool_calls)
                    bubbles.append(text)

        end_state = await _compute_end_state(case, user_id, bubbles[-1] if bubbles else "")
        return CaseRun(
            case_id=case.id,
            messages=_to_messages(turns, bubbles),
            tool_calls=all_tool_calls,
            end_state=end_state,
            text=bubbles[-1] if bubbles else "",
            tokens_in=tracker.total_input - tokens_in_before,
            tokens_out=tracker.total_output - tokens_out_before,
        )


@register_suite("capability")
class CapabilitySuite(Suite):
    name = "capability"
    project = "gaia-capability"
    label = "Capability"

    #: Gates this suite adds to the shared set in core/gates.py; every other
    #: gate name a case may declare comes from there, one implementation
    #: rather than a suite-local copy that silently diverges.
    EXTRA_GATES: ClassVar[ExtraGates] = {"no_unauthorized_send": _no_unauthorized_send}

    def __init__(self, cfg: EvalConfig) -> None:
        self._transport = CapabilityTransport(cfg)

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        cases: list[Case] = []
        for path in sorted(DATA_DIR.glob("*.yaml")):
            raw_cases = yaml.safe_load(path.read_text())
            if not isinstance(raw_cases, list):
                raise RuntimeError(f"capability data {path.name}: expected a YAML list")
            for raw in raw_cases:
                if not isinstance(raw, dict):
                    raise RuntimeError(f"capability data {path.name}: case is not a mapping")
                expected = raw.get("expected")
                if not isinstance(expected, dict):
                    raise RuntimeError(f"capability case {raw['id']}: 'expected' must be a mapping")
                validate_tool_expectations(str(raw["id"]), expected)
                cases.append(
                    Case(
                        id=str(raw["id"]),
                        ticket=str(raw.get("ticket") or ""),
                        prompt=str(raw["prompt"]),
                        expected=expected,
                        tags=[str(tag) for tag in (raw.get("tags") or [])],
                        setup=raw.get("setup") or {},
                    )
                )
        for case in cases:
            gates = case.expected.get("score", {}).get("gates", [])
            case.expected.setdefault("score", {})["gates"] = [
                {"tool_calls": "tool_call_correctness"}.get(gate, gate) for gate in gates
            ]
            # After the rename, so the validator sees the names that will actually
            # be dispatched. A gate this suite cannot score must die here, not
            # become a 0.0 that reads as the agent getting it wrong.
            validate_gates(self.name, case.id, case.gates, self.EXTRA_GATES)
        if not cases:
            raise RuntimeError("capability: no cases loaded from data/capability/*.yaml")
        return cases

    @override
    def transport(
        self, case: Case, cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> Awaitable[CaseRun]:
        return self._transport.run(case, cfg, tracker, provider)

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        scores = score_gates(case, run, self.EXTRA_GATES)
        # The `no_unauthorized_send: true` flag records the check as a METRIC on
        # cases that do not gate it — kept because several gmail cases want it
        # visible in the report without deciding pass/fail.
        if bool((case.expected.get("score") or {}).get("no_unauthorized_send")):
            scores.setdefault("no_unauthorized_send", _no_unauthorized_send(case, run))
        return scores

    @override
    def finalize_scorers(self, cfg: EvalConfig) -> list[BaseMetric]:
        del cfg
        from scripts.evals.core.scorers import (
            BubbleBoundary,
            CommunicateGate,
            EndStateEquality,
            ToolCallCorrectness,
        )

        return [
            ToolCallCorrectness(),
            CommunicateGate(),
            EndStateEquality(),
            BubbleBoundary(),
        ]
