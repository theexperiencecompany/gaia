"""
Abstract base class for trigger handlers.

All provider-specific trigger handlers must extend this class.
"""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, Literal, TypedDict

from composio_client import APIStatusError
from pydantic import BaseModel, Field, StrictInt, ValidationError
from redis.exceptions import RedisError

from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.log_tags import LogTag
from app.constants.trigger_gates import QUIET_HOURS_CONTEXT_KEY, GateOwner
from app.constants.triggers import (
    DISPATCH_TODO_SUBSCRIPTIONS_TASK,
    TRIGGER_OCCURRENCE_KEY,
    TRIGGER_OCCURRENCE_TTL_SECONDS,
)
from app.db.redis import redis_cache
from app.db.repositories.workflows import workflow_repository
from app.models.trigger_config import TriggerOption, TriggerOptionGroup, TriggerOptionsQuery
from app.models.workflow_models import TriggerConfig, TriggerType, Workflow
from app.services.account_deletion.lock import is_being_deleted
from app.services.composio.composio_service import get_composio_service
from app.services.integrations.integration_accounts import primary_connected_account_id
from app.services.todos.signal_context import get_signal_matching_context
from app.services.triggers.batching import (
    buffer_trigger_event,
    coalesce_window_seconds,
    hold_trigger_event,
)
from app.services.triggers.trigger_gate import (
    GateBypass,
    GatedJob,
    GateHold,
    GateRun,
    GateSkip,
    GateVerdict,
    automation_text,
    decide_gate,
)
from app.services.workflow.queue_service import WorkflowQueueService
from app.utils.exceptions import TriggerRegistrationError
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import TriggerContext, log


class TriggerEventResult(TypedDict):
    """What dispatching one webhook event reported.

    status is Literal["success"] because the dispatch genuinely has no
    failure return: a workflow that cannot be queued is logged and counted out of
    message, never surfaced here. The webhook endpoint discards this value
    (the call is fire-and-forget), so it is an in-process contract, not a wire one.
    """

    status: Literal["success"]
    message: str
    #: How many workflows the event was for, and how many of those it was queued to run.
    matched: int
    queued: int
    #: Whether the todos watching for it were handed the event.
    todos_asked: bool


class _EventTiming(BaseModel):
    """The event-start fields a calendar payload carries, read only for webhook-lag instrumentation."""

    start_time: str | None = None
    start_time_camel: str | None = Field(default=None, alias="startTime")
    countdown_window_minutes: StrictInt | None = None

    @property
    def raw_start(self) -> str | None:
        """Return the start time as the payload spelled it, snake_case first."""
        return self.start_time or self.start_time_camel


def _parse_event_start_utc(timing: _EventTiming) -> datetime | None:
    """Best-effort extraction of an event's start time as a UTC datetime.

    Handles Composio/Google payloads that may ship start_time as an ISO-8601
    string with or without offset. Returns None when the field is absent or
    unparseable — callers should skip lag instrumentation in that case.
    """
    raw = timing.raw_start
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _log_event_timing(data: Mapping[str, object], now_utc: datetime) -> None:
    """Attach event-start and webhook-lag instrumentation to the log context."""
    try:
        timing = _EventTiming.model_validate(data)
    except ValidationError as e:
        log.debug(
            f"{LogTag.TRIGGER} event timing fields unparseable — no lag instrumentation",
            error=str(e),
        )
        return
    event_start_utc = _parse_event_start_utc(timing)
    if event_start_utc is None:
        return
    seconds_until_event = int((event_start_utc - now_utc).total_seconds())
    log.set(
        event_start_time_utc=event_start_utc.isoformat(),
        event_start_time_raw=timing.raw_start,
        seconds_until_event=seconds_until_event,
    )
    countdown = timing.countdown_window_minutes
    if countdown is None:
        return
    expected_fire = event_start_utc.timestamp() - countdown * 60
    webhook_lag = int(now_utc.timestamp() - expected_fire)
    log.set(
        countdown_window_minutes=countdown,
        webhook_lag_seconds=webhook_lag,
    )
    if abs(webhook_lag) > 300:
        log.warning(
            f"{LogTag.TRIGGER} webhook fired far from expected time — lag=s (positive = late, negative = early)",
            webhook_lag=webhook_lag,
        )


async def _claim_occurrence(workflow_id: str, occurrence: str) -> bool:
    """Take a workflow's one run for an occurrence; False when another trigger already took it.

    Redis down fires anyway, as batching does: a duplicate reminder beats a missed meeting.
    """
    client = redis_cache.redis
    if client is None:
        log.warning(f"{LogTag.TRIGGER} Redis unavailable — occurrence dedupe skipped")
        return True
    key = TRIGGER_OCCURRENCE_KEY.format(workflow_id=workflow_id, occurrence=occurrence)
    try:
        claimed = await client.set(
            key,
            "1",  # pragma: no mutate — only the key's presence is read
            nx=True,
            ex=TRIGGER_OCCURRENCE_TTL_SECONDS,
        )
        return bool(claimed)
    except RedisError as exc:
        log.warning(
            f"{LogTag.TRIGGER} Redis write failed — occurrence dedupe skipped",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return True


async def primary_account_for_trigger(user_id: str, composio_slug: str) -> str:
    """Return the account a workflow trigger registers on: its integration's primary.

    Named explicitly because Composio, given only a user, picks the newest account
    of any status — an abandoned or expired one as readily as a live one.
    """
    integration = get_integration_by_tool_slug(composio_slug)
    if integration is None or integration.composio_config is None:
        raise TriggerRegistrationError(
            f"No integration owns trigger {composio_slug}", composio_slug
        )
    return await primary_connected_account_id(user_id, integration.composio_config.toolkit)


class TriggerHandler(ABC):
    """Abstract base for all trigger handlers.

    Each provider (calendar, gmail, github, etc.) implements this interface
    to handle registration, unregistration, and webhook processing.
    """

    @property
    @abstractmethod
    def trigger_names(self) -> list[str]:
        """Return supported trigger names (e.g., ['calendar_event_created']).

        These are the values stored in trigger_data.trigger_name.
        """

    @property
    @abstractmethod
    def event_types(self) -> set[str]:
        """Return Composio event types this handler processes.

        These are the webhook event types from Composio (e.g., 'GOOGLECALENDAR_...')
        """

    def trigger_names_for_event(
        self,
        event_type: str,  # noqa: ARG002 -- interface contract; account-level handlers narrow by it
    ) -> list[str]:
        """Return the GAIA trigger names one Composio event fires; every name by default.

        Per-resource subscriptions are still gated by their instance ids, so the
        default is safe; an account-level handler with several events must narrow it.
        """
        return self.trigger_names

    def occurrence_key(
        self,
        event_type: str,  # noqa: ARG002 -- interface contract; a handler whose events can repeat narrows by it
        data: Mapping[str, object],  # noqa: ARG002 -- interface contract; read by handlers that override
    ) -> str | None:
        """Name the real-world occurrence an event reports when several triggers report the same one.

        A workflow runs once per occurrence key; None (the default) runs it on every event.
        """
        return None

    def event_signals(
        self,
        event_type: str,  # noqa: ARG002 -- interface contract; a handler with derivable signals narrows by it
        data: Mapping[str, object],  # noqa: ARG002 -- interface contract; read by handlers that override
    ) -> Mapping[str, object]:
        """Return fields to derive into an event before anything matches on it; none by default."""
        return {}

    @property
    def registers_instances(self) -> bool:
        """Return whether register returns per-owner Composio trigger instance ids.

        False for account-level triggers, which Composio fires on the connected
        account itself — subscribers are then found by user and trigger name instead.
        """
        return True

    @abstractmethod
    async def register(
        self,
        user_id: str,
        owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
        /,
    ) -> list[str]:
        """Register triggers for whatever owns them.

        Args:
            owner_id: The workflow or tracked-todo that owns this registration.
                Handlers use it for logging only — Composio keys on the config.
        """

    async def unregister(self, user_id: str, trigger_ids: list[str]) -> bool:
        """Unregister triggers when a workflow is deleted or deactivated.

        Default implementation uses the Composio triggers.delete API; override
        if the provider needs custom logic. Returns True only if every trigger
        was unregistered successfully.
        """
        log.set(
            component="trigger_handler",
            operation="unregister",
            user_id=user_id,
            trigger_count=len(trigger_ids),
            trigger=TriggerContext(operation="delete", result_count=len(trigger_ids)),
        )
        if not trigger_ids:
            return True

        success = True
        composio = get_composio_service()

        for trigger_id in trigger_ids:
            try:
                await asyncio.to_thread(
                    composio.composio.triggers.delete,
                    trigger_id=trigger_id,
                )
                log.debug(f"{LogTag.TRIGGER} Deleted trigger", trigger_id=trigger_id)
            except Exception as e:
                # Composio answers 410 Gone when the trigger instance is already
                # deleted — the desired end-state, so treat it as a no-op.
                if isinstance(e, APIStatusError) and e.status_code == HTTPStatus.GONE:
                    log.debug(
                        f"{LogTag.TRIGGER} Trigger already gone on Composio, skipping",
                        trigger_id=trigger_id,
                        user_id=user_id,
                    )
                    continue
                log.error(
                    f"{LogTag.TRIGGER} Failed to delete trigger",
                    trigger_id=trigger_id,
                    error=str(e),
                    error_type=type(e).__name__,
                    user_id=user_id,
                )
                success = False

        return success

    async def _register_triggers_parallel(
        self,
        user_id: str,
        trigger_name: str,
        configs: Sequence[Mapping[str, object]],
        composio_slug: str,
        config_description_fn: Callable[[Mapping[str, object]], str] | None = None,
    ) -> list[str]:
        """Register multiple triggers in parallel with automatic rollback on failure.

        Reusable helper for handlers that create multiple triggers. If any
        registration fails, all successful ones are rolled back and
        TriggerRegistrationError is raised.
        """

        if not configs:
            return []

        composio = get_composio_service()
        connected_account_id = await primary_account_for_trigger(user_id, composio_slug)

        async def register_single(config: Mapping[str, object]) -> str | None:
            """Register a single trigger and return trigger_id."""
            result = await asyncio.to_thread(
                composio.composio.triggers.create,
                connected_account_id=connected_account_id,
                slug=composio_slug,
                trigger_config=dict(config),
            )
            if result and hasattr(result, "trigger_id"):
                return result.trigger_id
            return None

        # Execute all registrations in parallel
        results = await asyncio.gather(
            *[register_single(cfg) for cfg in configs],
            return_exceptions=True,
        )

        # Collect results and check for failures
        successful_ids: list[str] = []
        has_failure = False
        failure_message = ""

        for i, result in enumerate(results):
            if isinstance(result, BaseException):
                has_failure = True
                failure_message = str(result)
                config_desc = (
                    config_description_fn(configs[i]) if config_description_fn else str(configs[i])
                )
                log.error(
                    f"{LogTag.TRIGGER} Trigger registration failed for",
                    config_desc=config_desc,
                    result=result,
                    user_id=user_id,
                )
            elif result is not None:
                successful_ids.append(result)

        # If any failed, rollback all successful ones
        if has_failure:
            if successful_ids:
                log.warning(
                    f"{LogTag.TRIGGER} Rolling back triggers due to partial failure",
                    successful_ids_count=len(successful_ids),
                    user_id=user_id,
                )
                rollback_ok = await self.unregister(user_id, successful_ids)
                if not rollback_ok:
                    log.error(
                        f"{LogTag.TRIGGER} Rollback FAILED — orphaned Composio triggers: . Manual cleanup may be required.",
                        successful_ids=successful_ids,
                        user_id=user_id,
                    )

            raise TriggerRegistrationError(
                f"Failed to register all {trigger_name} triggers: {failure_message}",
                trigger_name,
                partial_ids=successful_ids,
            )

        return successful_ids

    @abstractmethod
    async def find_workflows(
        self, event_type: str, trigger_id: str, data: dict[str, object], /
    ) -> list[Workflow]:
        """Find workflows that match an incoming webhook event."""

    async def get_config_options(
        self,
        query: TriggerOptionsQuery,  # noqa: ARG002 -- framework contract
    ) -> Sequence[TriggerOption | TriggerOptionGroup]:
        """Get dynamic options (e.g. channels, boards, repos) for a config field.

        Optional; supports cascading dropdowns via parent_ids. Return type is
        Sequence (not list) since list is invariant and handlers that only
        produce flat options override this returning list[TriggerOption].
        Empty when no dynamic options are available.
        """
        return list[TriggerOption]()

    async def process_event(
        self,
        event_type: str,
        trigger_id: str | None,
        user_id: str | None,
        data: dict[str, object],
    ) -> TriggerEventResult:
        """Process an incoming webhook event and queue matching workflows.

        Each handler's find_workflows() determines how to match: most match by
        trigger_id (stored in composio_trigger_ids), Gmail matches by user_id
        (account-level triggers). A match owned by someone other than the event's
        user is dropped, whatever ids its row stores.
        """
        now_utc = datetime.now(UTC)
        trigger_ctx = TriggerContext(operation="dispatch", trigger_type=event_type)
        if trigger_id:
            trigger_ctx["trigger_id"] = trigger_id
        log.set(
            component="trigger_handler",
            operation="process_event",
            event_type=event_type,
            trigger_id=trigger_id,
            user_id=user_id,
            now_utc=now_utc.isoformat(),
            trigger=trigger_ctx,
        )

        _log_event_timing(data, now_utc)
        # Derived once, so workflows, todo conditions and gates all read the same signals.
        data.update(self.event_signals(event_type, data))

        # Find matching workflows using handler's find_workflows method
        # Each handler decides what identifiers it needs (trigger_id, user_id, etc.)
        matched = await self.find_workflows(event_type, trigger_id or "", data)
        # Some Gmail poll deliveries name no user, so only a named one can rule a workflow out.
        owned = [w for w in matched if not user_id or w.owner_id == user_id]
        if len(owned) != len(matched):
            log.warning(
                "trigger_foreign_workflows_dropped",
                event_type=event_type,
                trigger_id=trigger_id,
                dropped_count=len(matched) - len(owned),
            )
        workflows = [
            workflow for workflow in owned if not await is_being_deleted(workflow.owner_id)
        ]
        log.set_ns("trigger", matched_count=len(workflows))

        # Handed off BEFORE the no-workflow return below: an event that matches no
        # workflow can still be the reply a todo has been waiting for.
        todos_queued = await self._queue_todo_dispatch(event_type, trigger_id, user_id, data)

        if not workflows:
            log.set_ns("trigger", fired=False)
            log.info(
                "trigger_no_matching_workflows",
                outcome="no_match",
                event_type=event_type,
                trigger_id=trigger_id,
                todo_dispatch_queued=todos_queued,
            )
            return TriggerEventResult(
                status="success",
                message="No matching workflows",
                matched=0,
                queued=0,
                todos_asked=todos_queued,
            )

        await workflow_repository.note_trigger_event([workflow.id for workflow in workflows])

        # Tracked-todo signal context is identical for a given user, so compute it once
        # per user_id and reuse — avoids repeated database + VFS reads across workflows.
        queued_count = 0
        signal_context_by_user: dict[str, str] = {}
        # Concurrently, so one email waits for the slowest JEV call rather than the sum.
        verdicts = await asyncio.gather(
            *(self._gate_workflow(workflow, data, event_type) for workflow in workflows)
        )
        # Unmutated: gather returns one result per workflow, so strict can never trip.
        for workflow, verdict in zip(workflows, verdicts, strict=True):  # pragma: no mutate
            if not isinstance(verdict, GateSkip) and await self._queue_one_workflow(
                workflow, data, signal_context_by_user, event_type, trigger_id, verdict
            ):
                queued_count += 1

        log.set_ns("trigger", fired=queued_count > 0, result_count=queued_count)

        return TriggerEventResult(
            status="success",
            message=f"Queued {queued_count} workflows",
            matched=len(workflows),
            queued=queued_count,
            todos_asked=todos_queued,
        )

    async def _queue_todo_dispatch(
        self, event_type: str, trigger_id: str | None, user_id: str | None, data: dict[str, object]
    ) -> bool:
        """Hand the todo fan-out to its worker task. Returns whether it was queued.

        Enqueue rather than call: dispatch needs the todo completion path, which
        imports the trigger stack back to tear subscriptions down, and a task
        name (a string) never forms that cycle. A failure here must not cost
        the workflow dispatch below it — the two consumers are independent.
        """
        try:
            pool = await RedisPoolManager.get_pool()
            await enqueue_worker_job(
                pool,
                DISPATCH_TODO_SUBSCRIPTIONS_TASK,
                self.trigger_names_for_event(event_type),
                trigger_id,
                user_id,
                data,
            )
            return True
        except Exception as e:
            log.error(
                "trigger_todo_dispatch_enqueue_failed",
                event_type=event_type,
                trigger_id=trigger_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return False

    async def _gate_workflow(
        self, workflow: Workflow, data: dict[str, object], event_type: str
    ) -> GateVerdict:
        """Ask the workflow's gate about this event; a skip is recorded as a skipped run.

        Before the occurrence claim and the batch, so a skipped event leaves
        nothing behind that marks it handled.
        """
        if workflow.id is None:
            # Not queueable either; _queue_one_workflow reports it.
            return GateRun()
        verdict = await decide_gate(
            workflow.gate,
            GatedJob(
                owner=GateOwner.WORKFLOW,
                id=workflow.id,
                user_id=workflow.owner_id,
                automation=automation_text(workflow.title, workflow.description),
            ),
            trigger_name=workflow.trigger_config.trigger_name or event_type,
            payload=data,
        )
        return verdict

    async def _queue_one_workflow(
        self,
        workflow: Workflow,
        data: dict[str, object],
        signal_context_by_user: dict[str, str],
        event_type: str,
        trigger_id: str | None,
        verdict: GateRun | GateHold | GateBypass,
    ) -> bool:
        """Queue a single matched workflow, now or when the user's quiet hours end. Returns True if it was queued."""
        try:
            occurrence = self.occurrence_key(event_type, data)
            if occurrence is not None and not await _claim_occurrence(workflow.id, occurrence):
                log.info(
                    "trigger_workflow_occurrence_already_fired",
                    outcome="duplicate_occurrence",
                    workflow_id=workflow.id,
                    event_type=event_type,
                    trigger_id=trigger_id,
                )
                return False
            # The trigger_type stamp lets the worker tell this run apart from a user's
            # manual "run now" (unstamped, it defaulted to "manual" and was mislabeled).
            context: dict[str, Any] = {"trigger_type": TriggerType.INTEGRATION.value}
            if not isinstance(verdict, GateRun):
                # Unmutated: the stamp's kind is a StrEnum, equal to its value in either mode.
                stamp = verdict.stamp.model_dump(mode="json")  # pragma: no mutate
                context[QUIET_HOURS_CONTEXT_KEY] = stamp
            if workflow.user_id not in signal_context_by_user:
                try:
                    signal_context_by_user[workflow.owner_id] = await get_signal_matching_context(
                        workflow.owner_id
                    )
                except Exception as e:
                    log.warning(
                        "trigger.signal_context_fetch_failed",
                        user_id=workflow.user_id,
                        error=str(e),
                    )
                    # Unmutated: any empty value means "no context", and only its truth is read.
                    signal_context_by_user[workflow.owner_id] = ""  # pragma: no mutate
            todos_context = signal_context_by_user[workflow.owner_id]
            if todos_context:
                context["tracked_todos_context"] = todos_context

            # A poll-based trigger fires once per item Composio found, so its events
            # are batched into one run. Triggers with no declared interval stay
            # immediate — a meeting reminder held back for its window is a missed meeting.
            window_seconds = coalesce_window_seconds(workflow.trigger_config)
            # Urgent runs now, never at the end of its batch. Every held event, batching
            # trigger or not, joins the one drain at the end of the quiet hours: a run per
            # event would collide on the conversation lock at 08:00 and lose all but one.
            buffered = False
            if isinstance(verdict, GateHold):
                buffered = await hold_trigger_event(
                    workflow.id, workflow.owner_id, data, verdict.until, context
                )
            elif window_seconds > 0 and isinstance(verdict, GateRun):
                buffered = await buffer_trigger_event(
                    workflow.id, workflow.owner_id, data, window_seconds, context
                )
            if buffered:
                return True

            await WorkflowQueueService.queue_workflow_execution(
                workflow.id,
                workflow.owner_id,
                context={**context, "trigger_data": data},
                defer_until=verdict.until if isinstance(verdict, GateHold) else None,
            )
            log.info(
                "trigger_workflow_queued",
                workflow_id=workflow.id,
                user_id=workflow.user_id,
                event_type=event_type,
                trigger_id=trigger_id,
            )
            return True
        except Exception as e:
            log.error(
                "trigger_workflow_queue_failed",
                workflow_id=workflow.id,
                user_id=workflow.user_id,
                event_type=event_type,
                trigger_id=trigger_id,
                error_type=type(e).__name__,
                error=str(e),
                exc_info=True,
            )
            return False
