"""
Abstract base class for trigger handlers.

All provider-specific trigger handlers must extend this class.
"""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Literal, TypedDict

from composio_client import APIStatusError
from pydantic import BaseModel, Field, StrictInt, ValidationError

from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.log_tags import LogTag
from app.constants.tasks import HEAR_APP_EVENT
from app.models.app_event_models import AppEvent
from app.models.trigger_config import TriggerOption, TriggerOptionGroup, TriggerOptionsQuery
from app.models.workflow_models import TriggerConfig
from app.services.composio.composio_service import get_composio_service
from app.services.integrations.integration_accounts import primary_connected_account_id
from app.services.triggers.event_key import key_of
from app.utils.exceptions import TriggerRegistrationError
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import TriggerContext, log


class TriggerEventResult(TypedDict):
    """What dispatching one webhook event reported.

    status is Literal["success"] because the dispatch genuinely has no
    failure return: a task that cannot be queued is logged and counted out of
    message, never surfaced here. The webhook endpoint discards this value
    (the call is fire-and-forget), so it is an in-process contract, not a wire one.
    """

    status: Literal["success"]
    message: str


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


async def primary_account_for_trigger(user_id: str, composio_slug: str) -> str:
    """Return the account a task trigger registers on: its integration's primary.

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

        A task run once per occurrence key; None (the default) runs it on every event.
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
            owner_id: The task that owns this registration.
                Handlers use it for logging only — Composio keys on the config.
        """

    async def unregister(self, user_id: str, trigger_ids: list[str]) -> bool:
        """Unregister triggers when a task is deleted or deactivated.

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
        """Hand an app's event to the tasks that listen for it."""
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
        # Derived once, so conditions and gates all read the same signals.
        data.update(self.event_signals(event_type, data))
        key = key_of(data, self.occurrence_key(event_type, data))
        pool = await RedisPoolManager.get_pool()
        names = self.trigger_names_for_event(event_type)
        for name in names:
            # A job apiece: the webhook answers at once, and one name that breaks is tried again alone.
            await enqueue_worker_job(
                pool,
                HEAR_APP_EVENT,
                AppEvent(
                    trigger_name=name,
                    payload=data,
                    key=key,
                    user_id=user_id,
                    provider_trigger_id=trigger_id,
                    is_timed=self.is_timed(event_type),
                ),
            )
        return TriggerEventResult(status="success", message=f"Offered to {len(names)} listeners")

    def is_timed(
        self,
        event_type: str,  # noqa: ARG002 -- interface contract; a handler whose event is about a moment says so
    ) -> bool:
        """Whether an event is about a moment, like a meeting starting, so it waits for no others."""
        return False
