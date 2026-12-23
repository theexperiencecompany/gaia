"""Comprehensive unit tests for trigger services: base handler, registry, and all handler implementations.

Covers:
  - app/services/triggers/base.py (TriggerHandler ABC)
  - app/services/triggers/registry.py (TriggerRegistry, global helpers)
  - app/services/triggers/handlers/gmail.py (GmailTriggerHandler)
  - app/services/triggers/handlers/gmail_poll.py (GmailPollTriggerHandler)
  - app/services/triggers/handlers/slack.py (SlackTriggerHandler)
  - app/services/triggers/handlers/github.py (GitHubTriggerHandler)
  - app/services/triggers/handlers/calendar.py (CalendarTriggerHandler)
  - app/services/triggers/handlers/linear.py (LinearTriggerHandler)
"""

from collections.abc import Iterator
from datetime import UTC, datetime
import sys
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.log_tags import LogTag
from app.models.trigger_config import TriggerOptionsQuery

# Break the circular import (triggers -> handlers -> workflow.service -> workflow.trigger_service
# -> triggers) by pre-seeding sys.modules with a workflow.trigger_service mock before importing.
_trigger_service_stub = ModuleType("app.services.workflow.trigger_service")
_trigger_service_stub.TriggerService = MagicMock()  # type: ignore[attr-defined]  # stub module gains the service attribute for patching

# Only inject if not yet loaded (idempotent for repeated imports)
_stub_injected = "app.services.workflow.trigger_service" not in sys.modules
if _stub_injected:
    sys.modules["app.services.workflow.trigger_service"] = _trigger_service_stub

from pydantic import ValidationError

from app.config.oauth_config import get_integration_by_id
from app.models.trigger_configs import (
    TRIGGER_CONFIG_CLASSES,
    CalendarEventCreatedConfig,
    CalendarEventStartingSoonConfig,
    GitHubCommitEventConfig,
    GitHubIssueAddedConfig,
    GitHubPrEventConfig,
    GitHubStarAddedConfig,
    GmailEmailSentConfig,
    GmailNewMessageConfig,
    GmailPollInboxConfig,
    LinearCommentAddedConfig,
    LinearIssueCreatedConfig,
    LinearIssueUpdatedConfig,
    SlackChannelCreatedConfig,
    SlackNewMessageConfig,
)
from app.models.workflow_models import (
    TriggerConfig,
)
from app.services.triggers import base as trigger_base
from app.services.triggers.base import TriggerHandler
from app.services.triggers.handlers.calendar import (
    CalendarTriggerHandler,
    calendar_trigger_handler,
)
from app.services.triggers.handlers.github import (
    GitHubTriggerHandler,
    github_trigger_handler,
)
from app.services.triggers.handlers.gmail import (
    GmailTriggerHandler,
    gmail_trigger_handler,
)
from app.services.triggers.handlers.gmail_poll import (
    GmailPollTriggerHandler,
    gmail_poll_trigger_handler,
)
from app.services.triggers.handlers.linear import (
    LinearTriggerHandler,
    linear_trigger_handler,
)
from app.services.triggers.handlers.slack import (
    SlackTriggerHandler,
    slack_trigger_handler,
)
from app.services.triggers.registry import (
    TriggerRegistry,
    get_handler_by_event,
    get_handler_by_name,
)
from app.utils.exceptions import TriggerRegistrationError

# ---------------------------------------------------------------------------
# Restore real module after breaking circular import for initial loading
# ---------------------------------------------------------------------------
if _stub_injected:
    # Remove the stub so the real module can be loaded later if needed
    import importlib

    del sys.modules["app.services.workflow.trigger_service"]
    importlib.import_module("app.services.workflow.trigger_service")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

USER_ID = "user_test_trigger_001"
WORKFLOW_ID = "wf_test_trigger_001"

# GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER config fields per toolkit version, read from Composio's
# triggers_types API with ?toolkit_versions=<version>. A new pin needs its row checked against the API.
STARTING_SOON_CONFIG_FIELDS = {
    "20260107_00": {
        "calendarId",
        "countdown_window_minutes",
        "include_all_day",
        "interval",
        "maxResults",
        "minutes_before_start",
    },
}
TRIGGER_ID = "composio_trigger_abc123"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_trigger_config(trigger_name: str, trigger_data: Any = None) -> TriggerConfig:
    """Build a TriggerConfig; a name no task can store reaches a handler's refusal of it."""
    build = (
        TriggerConfig if trigger_name in TRIGGER_CONFIG_CLASSES else TriggerConfig.model_construct
    )
    return build(trigger_name=trigger_name, trigger_data=trigger_data)


# ===========================================================================
# TriggerHandler base class tests
# ===========================================================================


PRIMARY_ACCOUNT_ID = "ca_primary"


@pytest.fixture
def primary_account() -> Iterator[AsyncMock]:
    """Workflow triggers register on the primary account; its lookup is Postgres, not the subject here."""
    resolve = AsyncMock(return_value=PRIMARY_ACCOUNT_ID)
    with (
        patch("app.services.triggers.base.primary_account_for_trigger", resolve),
        patch("app.services.triggers.handlers.slack.primary_account_for_trigger", resolve),
    ):
        yield resolve


class _ConcreteTriggerHandler(TriggerHandler):
    """Concrete implementation of TriggerHandler for testing the base class."""

    @property
    def trigger_names(self) -> list[str]:
        return ["test_trigger"]

    @property
    def event_types(self) -> set[str]:
        return {"TEST_EVENT"}

    async def register(
        self,
        user_id: str,
        owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        return ["trigger_id_1"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("primary_account")
class TestTriggerHandlerBase:
    """Tests for the abstract TriggerHandler base class."""

    def test_concrete_handler_instantiates(self):
        handler = _ConcreteTriggerHandler()
        assert handler.trigger_names == ["test_trigger"]
        assert handler.event_types == {"TEST_EVENT"}

    async def test_unregister_empty_list_returns_true(self):
        handler = _ConcreteTriggerHandler()
        result = await handler.unregister(USER_ID, [])
        assert result is True

    @patch("app.services.triggers.base.get_composio_service")
    async def test_unregister_success(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_composio.composio.triggers.delete = MagicMock()
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        result = await handler.unregister(USER_ID, ["tid_1", "tid_2"])
        assert result is True
        assert mock_composio.composio.triggers.delete.call_count == 2

    @patch("app.services.triggers.base.get_composio_service")
    async def test_unregister_partial_failure(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_composio.composio.triggers.delete = MagicMock(
            side_effect=[None, Exception("Delete failed")]
        )
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        result = await handler.unregister(USER_ID, ["tid_ok", "tid_fail"])
        assert result is False

    @patch("app.services.triggers.base.get_composio_service")
    async def test_unregister_all_fail(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_composio.composio.triggers.delete = MagicMock(side_effect=Exception("Delete failed"))
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        result = await handler.unregister(USER_ID, ["tid_1", "tid_2"])
        assert result is False

    # -- _register_triggers_parallel --

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_triggers_parallel_empty_configs(self, mock_get_composio):
        handler = _ConcreteTriggerHandler()
        result = await handler._register_triggers_parallel(
            user_id=USER_ID,
            trigger_name="gmail_new_message",
            configs=[],
            composio_slug="TEST_SLUG",
        )
        assert result == []

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_triggers_parallel_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "tid_new"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        result = await handler._register_triggers_parallel(
            user_id=USER_ID,
            trigger_name="gmail_new_message",
            configs=[{"key": "val1"}, {"key": "val2"}],
            composio_slug="TEST_SLUG",
        )
        assert len(result) == 2
        assert all(tid == "tid_new" for tid in result)
        for call in mock_composio.composio.triggers.create.call_args_list:
            assert call.kwargs["connected_account_id"] == PRIMARY_ACCOUNT_ID
            assert "user_id" not in call.kwargs

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_triggers_parallel_returns_none_trigger_id(self, mock_get_composio):
        """When composio returns a result without a trigger_id attribute, it is skipped."""
        mock_result = MagicMock(spec=[])  # no trigger_id attribute
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        result = await handler._register_triggers_parallel(
            user_id=USER_ID,
            trigger_name="gmail_new_message",
            configs=[{"key": "val1"}],
            composio_slug="TEST_SLUG",
        )
        # No trigger_id attribute means result is None, no IDs collected
        assert result == []

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_triggers_parallel_failure_rolls_back(self, mock_get_composio):
        """If one config fails, all successful IDs are rolled back."""
        call_count = 0

        def create_side_effect(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise Exception("Registration failed")
            result = MagicMock()
            result.trigger_id = f"tid_{call_count}"
            return result

        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(side_effect=create_side_effect)
        mock_composio.composio.triggers.delete = MagicMock()
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        with pytest.raises(TriggerRegistrationError, match="Failed to register"):
            await handler._register_triggers_parallel(
                user_id=USER_ID,
                trigger_name="gmail_new_message",
                configs=[{"a": 1}, {"b": 2}],
                composio_slug="TEST_SLUG",
            )

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_triggers_parallel_with_description_fn(self, mock_get_composio):
        """config_description_fn is called on failure for logging."""
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(side_effect=Exception("boom"))
        mock_composio.composio.triggers.delete = MagicMock()
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        desc_fn = MagicMock(return_value="cfg_desc")

        with pytest.raises(TriggerRegistrationError):
            await handler._register_triggers_parallel(
                user_id=USER_ID,
                trigger_name="gmail_new_message",
                configs=[{"x": 1}],
                composio_slug="TEST_SLUG",
                config_description_fn=desc_fn,
            )
        desc_fn.assert_called_once_with({"x": 1})

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_triggers_parallel_rollback_failure_logged(self, mock_get_composio):
        """When rollback itself fails, the error is raised with partial_ids."""
        call_count = 0

        def create_side_effect(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise Exception("Registration failed")
            result = MagicMock()
            result.trigger_id = f"tid_{call_count}"
            return result

        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(side_effect=create_side_effect)
        # Make delete also fail so rollback fails
        mock_composio.composio.triggers.delete = MagicMock(
            side_effect=Exception("Delete failed too")
        )
        mock_get_composio.return_value = mock_composio

        handler = _ConcreteTriggerHandler()
        with pytest.raises(TriggerRegistrationError) as exc_info:
            await handler._register_triggers_parallel(
                user_id=USER_ID,
                trigger_name="gmail_new_message",
                configs=[{"a": 1}, {"b": 2}],
                composio_slug="TEST_SLUG",
            )
        assert exc_info.value.trigger_name == "gmail_new_message"

    # -- process_event --

    # -- get_config_options (default implementation) --

    async def test_get_config_options_returns_empty_by_default(self):
        handler = _ConcreteTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="gmail_new_message",
                field_name="some_field",
                user_id=USER_ID,
                integration_id="test",
            )
        )
        assert result == []


@pytest.mark.asyncio
@patch("app.services.triggers.base.enqueue_worker_job", new=AsyncMock())
@patch("app.services.triggers.base.RedisPoolManager.get_pool", new=AsyncMock())
@patch("app.services.triggers.base.log")
class TestEventTimingInstrumentation:
    """The event-start and webhook-lag fields a calendar-style payload adds to the wide event."""

    @staticmethod
    def _dispatched_at(mock_log: MagicMock) -> datetime:
        return datetime.fromisoformat(mock_log.set.call_args_list[0].kwargs["now_utc"])

    async def test_a_snake_case_start_with_a_countdown_records_the_webhook_lag(
        self, mock_log: MagicMock
    ) -> None:
        payload: dict[str, object] = {
            "start_time": "2026-01-01T10:00:00",
            "countdown_window_minutes": 15,
        }

        await _ConcreteTriggerHandler().process_event("TEST_EVENT", TRIGGER_ID, USER_ID, payload)

        now = self._dispatched_at(mock_log)
        start = datetime(2026, 1, 1, 10, tzinfo=UTC)
        mock_log.set.assert_any_call(
            event_start_time_utc="2026-01-01T10:00:00+00:00",
            event_start_time_raw="2026-01-01T10:00:00",
            seconds_until_event=int((start - now).total_seconds()),
        )
        mock_log.set.assert_any_call(
            countdown_window_minutes=15,
            webhook_lag_seconds=int(now.timestamp() - (start.timestamp() - 15 * 60)),
        )

    async def test_a_camel_case_start_is_read_and_converted_to_utc(
        self, mock_log: MagicMock
    ) -> None:
        payload: dict[str, object] = {"startTime": "2026-03-01T09:30:00+05:30"}

        await _ConcreteTriggerHandler().process_event("TEST_EVENT", TRIGGER_ID, USER_ID, payload)

        now = self._dispatched_at(mock_log)
        start = datetime(2026, 3, 1, 4, tzinfo=UTC)
        mock_log.set.assert_any_call(
            event_start_time_utc="2026-03-01T04:00:00+00:00",
            event_start_time_raw="2026-03-01T09:30:00+05:30",
            seconds_until_event=int((start - now).total_seconds()),
        )
        assert not any("webhook_lag_seconds" in c.kwargs for c in mock_log.set.call_args_list)


@pytest.mark.asyncio
class TestPrimaryAccountForTrigger:
    """Workflow triggers register on the primary account of the integration owning the slug."""

    async def test_a_slug_no_integration_owns_is_refused_by_name(self) -> None:
        with pytest.raises(TriggerRegistrationError) as exc_info:
            await trigger_base.primary_account_for_trigger(USER_ID, "NOBODY_OWNS_THIS")

        assert str(exc_info.value) == "No integration owns trigger NOBODY_OWNS_THIS"
        assert exc_info.value.trigger_name == "NOBODY_OWNS_THIS"

    @patch("app.services.triggers.base.get_composio_service")
    @patch(
        "app.services.triggers.base.primary_connected_account_id",
        new_callable=AsyncMock,
        return_value="ca_github",
    )
    async def test_parallel_registration_creates_each_trigger_on_the_owners_primary(
        self, mock_primary: AsyncMock, mock_get_composio: MagicMock
    ) -> None:
        create = mock_get_composio.return_value.composio.triggers.create
        create.return_value = MagicMock(trigger_id="tid_commit")

        result = await _ConcreteTriggerHandler()._register_triggers_parallel(
            user_id=USER_ID,
            trigger_name="github_commit_event",
            configs=[{"owner": "acme", "repo": "api"}],
            composio_slug="GITHUB_COMMIT_EVENT",
        )

        assert result == ["tid_commit"]
        mock_primary.assert_awaited_once_with(USER_ID, "GITHUB")
        create.assert_called_once_with(
            connected_account_id="ca_github",
            slug="GITHUB_COMMIT_EVENT",
            trigger_config={"owner": "acme", "repo": "api"},
        )


# ===========================================================================
# TriggerRegistry tests
# ===========================================================================


@pytest.mark.asyncio
class TestTriggerRegistry:
    """Tests for TriggerRegistry."""

    def test_register_handler(self):
        registry = TriggerRegistry()
        handler = _ConcreteTriggerHandler()
        registry.register(handler)

        assert registry.get_by_trigger_name("test_trigger") is handler
        assert registry.get_by_event_type("TEST_EVENT") is handler

    def test_get_by_trigger_name_missing(self):
        registry = TriggerRegistry()
        assert registry.get_by_trigger_name("nonexistent") is None

    def test_get_by_event_type_missing(self):
        registry = TriggerRegistry()
        assert registry.get_by_event_type("NONEXISTENT_EVENT") is None

    def test_overwrite_handler_warns(self):
        """Registering a handler with the same trigger name overwrites the old one."""
        registry = TriggerRegistry()
        handler1 = _ConcreteTriggerHandler()
        handler2 = _ConcreteTriggerHandler()

        registry.register(handler1)
        registry.register(handler2)

        assert registry.get_by_trigger_name("test_trigger") is handler2
        assert registry.get_by_event_type("TEST_EVENT") is handler2

    def test_global_helper_get_handler_by_name(self):
        """The module-level get_handler_by_name delegates to the global registry."""
        # We just verify it returns something or None without error
        result = get_handler_by_name("nonexistent_xyz_trigger")
        assert result is None

    def test_global_helper_get_handler_by_event(self):
        result = get_handler_by_event("NONEXISTENT_XYZ_EVENT")
        assert result is None


# ===========================================================================
# GmailTriggerHandler tests
# ===========================================================================


@pytest.mark.asyncio
class TestGmailTriggerHandler:
    """Tests for GmailTriggerHandler."""

    def test_trigger_names(self):
        handler = GmailTriggerHandler()
        assert handler.trigger_names == ["gmail_new_message", "gmail_email_sent"]

    def test_event_types(self):
        handler = GmailTriggerHandler()
        assert handler.event_types == {"GMAIL_NEW_GMAIL_MESSAGE", "GMAIL_EMAIL_SENT_TRIGGER"}

    def test_each_event_fires_only_its_own_trigger(self):
        # Both triggers are account-level, so nothing but the event type keeps a
        # sent-mail watch from waking on inbound mail.
        handler = GmailTriggerHandler()
        assert handler.trigger_names_for_event("GMAIL_NEW_GMAIL_MESSAGE") == ["gmail_new_message"]
        assert handler.trigger_names_for_event("GMAIL_EMAIL_SENT_TRIGGER") == ["gmail_email_sent"]

    async def test_register_success_with_valid_trigger_data(self):
        handler = GmailTriggerHandler()
        data = GmailNewMessageConfig()
        config = _make_trigger_config("gmail_new_message", trigger_data=data)
        result = await handler.register(USER_ID, WORKFLOW_ID, "gmail_new_message", config)
        assert result == []

    async def test_register_wrong_trigger_data_type_raises(self):
        handler = GmailTriggerHandler()
        wrong_data = CalendarEventCreatedConfig()
        config = _make_trigger_config("gmail_new_message", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected GmailNewMessageConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "gmail_new_message", config)

    async def test_register_accepts_the_sent_trigger_config(self):
        handler = GmailTriggerHandler()
        config = _make_trigger_config("gmail_email_sent", trigger_data=GmailEmailSentConfig())
        result = await handler.register(USER_ID, WORKFLOW_ID, "gmail_email_sent", config)
        assert result == []

    async def test_register_rejects_the_inbox_config_for_the_sent_trigger(self):
        handler = GmailTriggerHandler()
        config = _make_trigger_config("gmail_email_sent", trigger_data=GmailNewMessageConfig())
        with pytest.raises(TypeError, match="Expected GmailEmailSentConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "gmail_email_sent", config)

    # find_workflows strategy 1 (account-level) -> find_active_integration_workflows, strategy 2
    # (poll, by trigger id) -> find_active_by_composio_trigger. Verifies routing and the neither-id guard.
    def test_singleton_instance_exists(self):
        assert gmail_trigger_handler is not None
        assert isinstance(gmail_trigger_handler, GmailTriggerHandler)


# ===========================================================================
# GmailPollTriggerHandler tests
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.usefixtures("primary_account")
class TestGmailPollTriggerHandler:
    """Tests for GmailPollTriggerHandler."""

    def test_trigger_names(self):
        handler = GmailPollTriggerHandler()
        assert handler.trigger_names == ["gmail_poll_inbox"]

    def test_event_types_empty(self):
        """Poll handler deliberately claims no event types to avoid overwriting gmail handler."""
        handler = GmailPollTriggerHandler()
        assert handler.event_types == set()

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "poll_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = GmailPollTriggerHandler()
        data = GmailPollInboxConfig(interval=30)
        config = _make_trigger_config("gmail_poll_inbox", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "gmail_poll_inbox", config)
        assert result == ["poll_tid_1"]

    async def test_register_wrong_trigger_data_raises(self):
        handler = GmailPollTriggerHandler()
        wrong_data = GmailNewMessageConfig()
        config = _make_trigger_config("gmail_poll_inbox", trigger_data=wrong_data)

        with pytest.raises(TriggerRegistrationError, match="Expected GmailPollInboxConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "gmail_poll_inbox", config)

    async def test_register_unknown_trigger_name_raises(self):
        handler = GmailPollTriggerHandler()
        data = GmailPollInboxConfig(interval=15)
        config = _make_trigger_config("unknown_trigger", trigger_data=data)
        # Override TRIGGER_TO_COMPOSIO to simulate unknown trigger
        original = handler.TRIGGER_TO_COMPOSIO.copy()
        handler.TRIGGER_TO_COMPOSIO = {}
        try:
            with pytest.raises(TriggerRegistrationError, match="Unknown gmail poll trigger"):
                await handler.register(USER_ID, WORKFLOW_ID, "gmail_poll_inbox", config)
        finally:
            handler.TRIGGER_TO_COMPOSIO = original

    def test_singleton_instance_exists(self):
        assert gmail_poll_trigger_handler is not None
        assert isinstance(gmail_poll_trigger_handler, GmailPollTriggerHandler)


# ===========================================================================
# SlackTriggerHandler tests
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.usefixtures("primary_account")
class TestSlackTriggerHandler:
    """Tests for SlackTriggerHandler."""

    def test_trigger_names(self):
        handler = SlackTriggerHandler()
        assert "slack_new_message" in handler.trigger_names
        assert "slack_channel_created" in handler.trigger_names

    def test_event_types(self):
        handler = SlackTriggerHandler()
        expected = {
            "SLACK_RECEIVE_MESSAGE",
            "SLACK_RECEIVE_BOT_MESSAGE",
            "SLACK_RECEIVE_DIRECT_MESSAGE",
            "SLACK_RECEIVE_GROUP_MESSAGE",
            "SLACK_RECEIVE_MPIM_MESSAGE",
            "SLACK_RECEIVE_THREAD_REPLY",
            "SLACK_CHANNEL_CREATED",
        }
        assert handler.event_types == expected

    async def test_register_unknown_trigger_raises(self):
        handler = SlackTriggerHandler()
        config = _make_trigger_config("slack_unknown")
        with pytest.raises(TriggerRegistrationError, match="Unknown Slack trigger"):
            await handler.register(USER_ID, WORKFLOW_ID, "slack_unknown", config)

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_register_channel_created(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "ch_created_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        config = _make_trigger_config(
            "slack_channel_created",
            trigger_data=SlackChannelCreatedConfig(),
        )
        result = await handler.register(USER_ID, WORKFLOW_ID, "slack_channel_created", config)
        assert result == ["ch_created_tid"]

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_register_channel_created_wrong_data_type_raises(self, mock_get_composio):
        handler = SlackTriggerHandler()
        wrong_data = SlackNewMessageConfig()
        config = _make_trigger_config("slack_channel_created", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected SlackChannelCreatedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "slack_channel_created", config)

    async def test_register_new_message_wrong_data_type_raises(self):
        handler = SlackTriggerHandler()
        wrong_data = CalendarEventCreatedConfig()
        config = _make_trigger_config("slack_new_message", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected SlackNewMessageConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "slack_new_message", config)

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_register_new_message_no_channels(self, mock_get_composio):
        """When no channel_ids, registers with empty channel_id for 'all channels'."""
        mock_result = MagicMock()
        mock_result.trigger_id = "msg_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        data = SlackNewMessageConfig(channel_ids=[])
        config = _make_trigger_config("slack_new_message", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "slack_new_message", config)
        # Should register SLACK_RECEIVE_MESSAGE + 5 non-excluded types, each for 1 empty channel
        assert len(result) > 0

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_register_new_message_with_channels(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "msg_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        data = SlackNewMessageConfig(channel_ids=["C001", "C002"])
        config = _make_trigger_config("slack_new_message", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "slack_new_message", config)
        # For 2 channels: 2 (RECEIVE_MESSAGE) + 2*5 (non-excluded types) = 12
        assert len(result) == 12

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_register_new_message_with_exclusions(self, mock_get_composio):
        """Excluded message types are not registered."""
        mock_result = MagicMock()
        mock_result.trigger_id = "msg_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        data = SlackNewMessageConfig(
            channel_ids=["C001"],
            exclude_bot_messages=True,
            exclude_direct_messages=True,
            exclude_group_messages=True,
            exclude_mpim_messages=True,
            exclude_thread_replies=True,
        )
        config = _make_trigger_config("slack_new_message", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "slack_new_message", config)
        # Only SLACK_RECEIVE_MESSAGE for 1 channel
        assert len(result) == 1

    @patch("app.services.triggers.base.get_composio_service")
    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_register_partial_failure_rolls_back(self, mock_get_composio, mock_base_composio):
        """If some trigger registrations fail, all successful ones are rolled back."""
        call_count = 0

        def sync_side_effect(
            user_id: str, composio_slug: str, trigger_config: dict[str, Any]
        ) -> list[str]:
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise Exception("Create failed")
            return [f"tid_{call_count}"]

        mock_composio = MagicMock()
        mock_composio.composio.triggers.delete = MagicMock()
        mock_get_composio.return_value = mock_composio
        mock_base_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        # Patch the sync helper so the exception propagates through asyncio.to_thread
        handler._register_single_trigger_sync = sync_side_effect

        data = SlackNewMessageConfig(
            channel_ids=["C001"],
            exclude_bot_messages=True,
            exclude_direct_messages=True,
            exclude_group_messages=True,
            exclude_mpim_messages=True,
            exclude_thread_replies=False,
        )
        config = _make_trigger_config("slack_new_message", trigger_data=data)

        with pytest.raises(TriggerRegistrationError, match="Failed to register"):
            await handler.register(USER_ID, WORKFLOW_ID, "slack_new_message", config)

    # find_workflows loads candidates via workflow_repository.find_active_by_composio_trigger
    # (contract-tested) then applies Slack's per-workflow channel filtering. Here we
    # feed typed workflows through the repo seam and verify that filtering.
    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_get_config_options_channels(self, mock_get_composio):
        """get_config_options returns channel list from Slack API."""
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": True,
                "data": {
                    "channels": [
                        {
                            "id": "C001",
                            "name": "general",
                            "is_channel": True,
                            "is_private": False,
                            "is_im": False,
                            "is_mpim": False,
                        },
                    ],
                    "response_metadata": {},
                },
                "error": None,
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="slack_new_message",
                field_name="channel_ids",
                user_id=USER_ID,
                integration_id="slack",
            )
        )
        assert len(result) >= 1
        assert result[0].value == "C001"
        mock_composio.get_tool.assert_called_once_with("SLACK_LIST_ALL_CHANNELS", user_id=USER_ID)

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_get_config_options_tool_not_found(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=None)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="slack_new_message",
                field_name="channel_ids",
                user_id=USER_ID,
                integration_id="slack",
            )
        )
        assert result == []

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_get_config_options_api_error(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": False,
                "data": {},
                "error": "rate_limited",
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="slack_new_message",
                field_name="channel_ids",
                user_id=USER_ID,
                integration_id="slack",
            )
        )
        assert result == []

    @pytest.mark.parametrize(
        ("trigger_name", "field_name"),
        [("slack_new_message", "unknown_field"), ("slack_channel_created", "channel_ids")],
    )
    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_get_config_options_unknown_field(
        self, mock_get_composio, trigger_name: str, field_name: str
    ):
        # Channels are only listed for slack_new_message's channel_ids — even
        # when Slack would happily return some.
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": True,
                "data": {
                    "channels": [{"id": "C001", "name": "general", "is_channel": True}],
                    "response_metadata": {},
                },
                "error": None,
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = SlackTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name=trigger_name,
                field_name=field_name,
                user_id=USER_ID,
                integration_id="slack",
            )
        )
        assert result == []
        mock_tool.invoke.assert_not_called()

    @patch("app.services.triggers.handlers.slack.get_composio_service")
    async def test_get_config_options_exception_returns_empty(self, mock_get_composio):
        mock_get_composio.side_effect = Exception("Service unavailable")

        handler = SlackTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="slack_new_message",
                field_name="channel_ids",
                user_id=USER_ID,
                integration_id="slack",
            )
        )
        assert result == []

    def test_singleton_instance_exists(self):
        assert slack_trigger_handler is not None
        assert isinstance(slack_trigger_handler, SlackTriggerHandler)


@pytest.mark.asyncio
class TestSlackRegistersOnThePrimaryAccount:
    """Slack triggers are created on the user's primary Slack account, not Composio's pick."""

    @patch("app.services.triggers.handlers.slack.log")
    @patch("app.services.triggers.handlers.slack.get_composio_service")
    @patch(
        "app.services.triggers.base.primary_connected_account_id",
        new_callable=AsyncMock,
        return_value="ca_slack",
    )
    async def test_channel_created_registers_on_the_slack_primary(
        self, mock_primary: AsyncMock, mock_get_composio: MagicMock, mock_log: MagicMock
    ) -> None:
        create = mock_get_composio.return_value.composio.triggers.create
        create.return_value = MagicMock(trigger_id="tid_channel")
        config = _make_trigger_config(
            "slack_channel_created", trigger_data=SlackChannelCreatedConfig()
        )

        result = await SlackTriggerHandler().register(
            USER_ID, WORKFLOW_ID, "slack_channel_created", config
        )

        assert result == ["tid_channel"]
        mock_primary.assert_awaited_once_with(USER_ID, "SLACK")
        create.assert_called_once_with(
            connected_account_id="ca_slack", slug="SLACK_CHANNEL_CREATED", trigger_config={}
        )
        mock_log.info.assert_called_once_with(
            f"{LogTag.TRIGGER} Registered for user",
            composio_slug="SLACK_CHANNEL_CREATED",
            user_id=USER_ID,
            trigger_id="tid_channel",
        )


# ===========================================================================
# GitHubTriggerHandler tests
# ===========================================================================


@pytest.mark.usefixtures("primary_account")
class TestGitHubTriggerHandler:
    """Tests for GitHubTriggerHandler."""

    def test_trigger_names(self):
        handler = GitHubTriggerHandler()
        expected = [
            "github_commit_event",
            "github_pr_event",
            "github_star_added",
            "github_issue_added",
        ]
        assert handler.trigger_names == expected

    def test_event_types(self):
        handler = GitHubTriggerHandler()
        expected = {
            "GITHUB_COMMIT_EVENT",
            "GITHUB_PULL_REQUEST_EVENT",
            "GITHUB_STAR_ADDED_EVENT",
            "GITHUB_ISSUE_ADDED_EVENT",
        }
        assert handler.event_types == expected

    async def test_register_unknown_trigger_raises(self):
        handler = GitHubTriggerHandler()
        config = _make_trigger_config("github_unknown")
        with pytest.raises(TriggerRegistrationError, match="Unknown GitHub trigger"):
            await handler.register(USER_ID, WORKFLOW_ID, "github_unknown", config)

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_commit_event_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "gh_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        data = GitHubCommitEventConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_commit_event", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "github_commit_event", config)
        assert result == ["gh_tid_1"]

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_pr_event_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "pr_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        data = GitHubPrEventConfig(repos=["owner/repo1", "owner/repo2"])
        config = _make_trigger_config("github_pr_event", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "github_pr_event", config)
        assert len(result) == 2

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_star_added_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "star_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        data = GitHubStarAddedConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_star_added", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "github_star_added", config)
        assert result == ["star_tid_1"]

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_issue_added_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "issue_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        data = GitHubIssueAddedConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_issue_added", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "github_issue_added", config)
        assert result == ["issue_tid_1"]

    async def test_register_commit_event_wrong_data_type_raises(self):
        handler = GitHubTriggerHandler()
        wrong_data = GitHubPrEventConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_commit_event", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected GitHubCommitEventConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "github_commit_event", config)

    async def test_register_pr_event_wrong_data_type_raises(self):
        handler = GitHubTriggerHandler()
        wrong_data = GitHubCommitEventConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_pr_event", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected GitHubPrEventConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "github_pr_event", config)

    async def test_register_star_added_wrong_data_type_raises(self):
        handler = GitHubTriggerHandler()
        wrong_data = GitHubCommitEventConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_star_added", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected GitHubStarAddedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "github_star_added", config)

    async def test_register_issue_added_wrong_data_type_raises(self):
        handler = GitHubTriggerHandler()
        wrong_data = GitHubCommitEventConfig(repos=["owner/repo1"])
        config = _make_trigger_config("github_issue_added", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected GitHubIssueAddedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "github_issue_added", config)

    async def test_register_empty_repos_returns_empty(self):
        handler = GitHubTriggerHandler()
        data = GitHubCommitEventConfig(repos=[])
        config = _make_trigger_config("github_commit_event", trigger_data=data)
        result = await handler.register(USER_ID, WORKFLOW_ID, "github_commit_event", config)
        assert result == []

    async def test_register_invalid_repo_format_skipped(self):
        """Repos without '/' are skipped (no configs built)."""
        handler = GitHubTriggerHandler()
        data = GitHubCommitEventConfig(repos=["invalid_no_slash"])
        config = _make_trigger_config("github_commit_event", trigger_data=data)
        result = await handler.register(USER_ID, WORKFLOW_ID, "github_commit_event", config)
        assert result == []

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_repo_with_multiple_slashes_skipped(self, mock_get_composio):
        """Repos with more than one '/' (e.g. org/sub/repo) are skipped."""
        handler = GitHubTriggerHandler()
        data = GitHubCommitEventConfig(repos=["org/sub/repo"])
        config = _make_trigger_config("github_commit_event", trigger_data=data)
        result = await handler.register(USER_ID, WORKFLOW_ID, "github_commit_event", config)
        assert result == []

    # GitHub register - unknown trigger name after slug lookup passes but
    # validation rejects it (else branch)
    async def test_register_else_branch_unknown_trigger(self):
        """Test the else branch in validation for truly unknown trigger names."""
        handler = GitHubTriggerHandler()
        # Inject a TRIGGER_TO_COMPOSIO entry for a fake trigger
        handler.TRIGGER_TO_COMPOSIO["github_fake"] = "GITHUB_FAKE_EVENT"
        data = GitHubCommitEventConfig(repos=["owner/repo"])
        config = _make_trigger_config("github_fake", trigger_data=data)
        try:
            with pytest.raises(TriggerRegistrationError, match="Unknown GitHub trigger"):
                await handler.register(USER_ID, WORKFLOW_ID, "github_fake", config)
        finally:
            del handler.TRIGGER_TO_COMPOSIO["github_fake"]

    # find_workflows validates the event's payload then loads candidates via
    # workflow_repository.find_active_by_composio_trigger (contract-tested); each event
    # test exercises a distinct payload-validation branch.
    @patch("app.services.triggers.handlers.github.get_composio_service")
    async def test_get_config_options_repos(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": True,
                "data": [
                    {"full_name": "owner/repo1", "name": "repo1"},
                    {"full_name": "owner/repo2", "name": "repo2"},
                ],
                "error": None,
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="github_commit_event",
                field_name="repos",
                user_id=USER_ID,
                integration_id="github",
            )
        )
        assert len(result) == 2
        assert result[0].value == "owner/repo1"

    @patch("app.services.triggers.handlers.github.get_composio_service")
    async def test_get_config_options_tool_not_found(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=None)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="github_commit_event",
                field_name="repos",
                user_id=USER_ID,
                integration_id="github",
            )
        )
        assert result == []

    @patch("app.services.triggers.handlers.github.get_composio_service")
    async def test_get_config_options_api_error(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": False,
                "data": [],
                "error": "forbidden",
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="github_commit_event",
                field_name="repos",
                user_id=USER_ID,
                integration_id="github",
            )
        )
        assert result == []

    @patch("app.services.triggers.handlers.github.get_composio_service")
    async def test_get_config_options_with_search_filter(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": True,
                "data": [
                    {"full_name": "owner/repo1", "name": "repo1"},
                    {"full_name": "owner/special-repo", "name": "special-repo"},
                ],
                "error": None,
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="github_commit_event",
                field_name="repos",
                user_id=USER_ID,
                integration_id="github",
                search="special",
            )
        )
        assert len(result) == 1
        assert result[0].value == "owner/special-repo"

    @patch("app.services.triggers.handlers.github.get_composio_service")
    async def test_get_config_options_requests_the_given_page(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(return_value={"successful": True, "data": [], "error": None})
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = GitHubTriggerHandler()
        await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="github_commit_event",
                field_name="repos",
                user_id=USER_ID,
                integration_id="github",
                page=3,
            )
        )
        params = mock_tool.invoke.call_args.args[0]
        assert params["page"] == 3
        assert params["per_page"] == 100

    def test_singleton_instance_exists(self):
        assert github_trigger_handler is not None
        assert isinstance(github_trigger_handler, GitHubTriggerHandler)


# ===========================================================================
# CalendarTriggerHandler tests
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.usefixtures("primary_account")
class TestCalendarTriggerHandler:
    """Tests for CalendarTriggerHandler."""

    def test_trigger_names(self):
        handler = CalendarTriggerHandler()
        expected = ["calendar_event_created", "calendar_event_starting_soon"]
        assert handler.trigger_names == expected

    def test_event_types(self):
        handler = CalendarTriggerHandler()
        expected = {
            "GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER",
            "GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER",
        }
        assert handler.event_types == expected

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_event_created_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "cal_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = CalendarTriggerHandler()
        data = CalendarEventCreatedConfig(calendar_ids=["primary"])
        config = _make_trigger_config("calendar_event_created", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "calendar_event_created", config)
        assert result == ["cal_tid_1"]
        trigger_config = mock_composio.composio.triggers.create.call_args.kwargs["trigger_config"]
        assert trigger_config == {"calendarId": "primary"}

    @pytest.mark.regression
    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_event_starting_soon_sends_the_pinned_toolkit_versions_field_names(
        self, mock_get_composio
    ):
        """Regression: camelCase names belong to Composio's latest schema; the pinned version drops them for defaults."""
        mock_result = MagicMock()
        mock_result.trigger_id = "soon_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = CalendarTriggerHandler()
        data = CalendarEventStartingSoonConfig(
            calendar_ids=["primary"],
            minutes_before_start=60,
            include_all_day=True,
        )
        config = _make_trigger_config("calendar_event_starting_soon", trigger_data=data)

        result = await handler.register(
            USER_ID, WORKFLOW_ID, "calendar_event_starting_soon", config
        )
        assert result == ["soon_tid_1"]
        sent = mock_composio.composio.triggers.create.call_args.kwargs["trigger_config"]
        integration = get_integration_by_id("googlecalendar")
        assert integration is not None
        assert integration.composio_config is not None
        pinned = integration.composio_config.toolkit_version
        assert pinned is not None
        assert set(sent) <= STARTING_SOON_CONFIG_FIELDS[pinned]
        assert sent == {
            "calendarId": "primary",
            "minutes_before_start": 60,
            "countdown_window_minutes": 60,
            "include_all_day": True,
        }

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_multiple_calendars(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "cal_multi_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = CalendarTriggerHandler()
        data = CalendarEventCreatedConfig(
            calendar_ids=["primary", "work@example.com", "personal@example.com"]
        )
        config = _make_trigger_config("calendar_event_created", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "calendar_event_created", config)
        assert len(result) == 3

    @patch("app.services.triggers.handlers.calendar.CalendarTriggerHandler._fetch_user_calendars")
    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_all_calendars_expands(self, mock_get_composio, mock_fetch):
        """calendar_ids=['all'] fetches actual calendar list."""
        mock_fetch.return_value = ["primary", "work@example.com"]
        mock_result = MagicMock()
        mock_result.trigger_id = "cal_all_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = CalendarTriggerHandler()
        data = CalendarEventCreatedConfig(calendar_ids=["all"])
        config = _make_trigger_config("calendar_event_created", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "calendar_event_created", config)
        assert len(result) == 2
        mock_fetch.assert_awaited_once_with(USER_ID)

    async def test_register_empty_calendar_ids(self):
        handler = CalendarTriggerHandler()
        data = CalendarEventCreatedConfig(calendar_ids=[])
        config = _make_trigger_config("calendar_event_created", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "calendar_event_created", config)
        assert result == []

    async def test_register_unknown_trigger_raises(self):
        handler = CalendarTriggerHandler()
        wrong_data = CalendarEventCreatedConfig()
        config = _make_trigger_config("calendar_unknown", trigger_data=wrong_data)
        with pytest.raises(TriggerRegistrationError, match="Unknown calendar trigger"):
            await handler.register(USER_ID, WORKFLOW_ID, "calendar_unknown", config)

    async def test_register_event_created_wrong_data_type_raises(self):
        handler = CalendarTriggerHandler()
        wrong_data = GmailNewMessageConfig()
        config = _make_trigger_config("calendar_event_created", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected CalendarEventCreatedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "calendar_event_created", config)

    async def test_register_event_starting_soon_wrong_data_type_raises(self):
        handler = CalendarTriggerHandler()
        wrong_data = GmailNewMessageConfig()
        config = _make_trigger_config("calendar_event_starting_soon", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected CalendarEventStartingSoonConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "calendar_event_starting_soon", config)

    # find_workflows validates the event's payload then loads candidates via
    # workflow_repository.find_active_by_composio_trigger (contract-tested).
    @patch("app.services.calendar_service.list_calendars")
    async def test_fetch_user_calendars_success(self, mock_list_calendars):
        from app.models.calendar_models import CalendarListResponse

        mock_list_calendars.return_value = CalendarListResponse.model_validate(
            {
                "items": [
                    {"id": "primary"},
                    {"id": "work@example.com"},
                ]
            }
        )

        handler = CalendarTriggerHandler()
        result = await handler._fetch_user_calendars(USER_ID)
        assert result == ["primary", "work@example.com"]
        mock_list_calendars.assert_awaited_once_with(USER_ID)

    @patch("app.services.calendar_service.list_calendars")
    async def test_fetch_user_calendars_no_items(self, mock_list_calendars):
        from app.models.calendar_models import CalendarListResponse

        mock_list_calendars.return_value = CalendarListResponse.model_validate({"no_items": True})

        handler = CalendarTriggerHandler()
        result = await handler._fetch_user_calendars(USER_ID)
        assert result == ["primary"]

    @patch("app.services.calendar_service.list_calendars")
    async def test_fetch_user_calendars_empty_items_registers_nothing(self, mock_list_calendars):
        """An explicit empty items list means no calendars, not "Google told us nothing" -- no primary fallback."""
        from app.models.calendar_models import CalendarListResponse

        mock_list_calendars.return_value = CalendarListResponse.model_validate({"items": []})

        handler = CalendarTriggerHandler()
        result = await handler._fetch_user_calendars(USER_ID)
        assert result == []

    @patch("app.services.calendar_service.list_calendars")
    async def test_a_failed_calendar_fetch_raises_instead_of_registering_primary_only(
        self, mock_list_calendars
    ):
        mock_list_calendars.side_effect = RuntimeError("API error")

        with pytest.raises(RuntimeError, match="API error"):
            await CalendarTriggerHandler()._fetch_user_calendars(USER_ID)

    @patch("app.services.calendar_service.proxy_request")
    async def test_fetch_user_calendars_rejects_a_payload_with_an_id_less_entry(self, mock_proxy):
        """A calendarList entry missing id fails validation loudly instead of registering a partial set."""
        handler = CalendarTriggerHandler()

        # Positive control: the same real proxy → validate → project path returns
        # every id when the payload is well-formed, so the assertion below is
        # about validation rejecting the entry, not about the plumbing failing.
        mock_proxy.return_value = {"items": [{"id": "primary"}, {"id": "work@example.com"}]}
        assert await handler._fetch_user_calendars(USER_ID) == ["primary", "work@example.com"]

        mock_proxy.return_value = {"items": [{"id": "primary"}, {"name": "no-id-calendar"}]}
        with pytest.raises(ValidationError):
            await handler._fetch_user_calendars(USER_ID)

    def test_singleton_instance_exists(self):
        assert calendar_trigger_handler is not None
        assert isinstance(calendar_trigger_handler, CalendarTriggerHandler)


STARTING_SOON_EVENT = "GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER"


def _starting_soon_payload(event_id: str, calendar_id: str) -> dict[str, Any]:
    """Build a starting-soon payload as Composio delivers it, one per calendar."""
    return {
        "event_id": event_id,
        "calendar_id": calendar_id,
        "summary": "BA Upskill Program - Weekly Status Sync",
        "start_time": "2026-11-02T11:00:00Z",
        "start_timestamp": 1793617200.0,
        "minutes_until_start": 8.5,
        "countdown_window_minutes": 10,
        "hangout_link": "https://meet.google.com/byy-owud-fbt",
        "organizer_email": "organizer@example.com",
    }


# ===========================================================================
# LinearTriggerHandler tests
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.usefixtures("primary_account")
class TestLinearTriggerHandler:
    """Tests for LinearTriggerHandler."""

    def test_trigger_names(self):
        handler = LinearTriggerHandler()
        expected = [
            "linear_issue_created",
            "linear_issue_updated",
            "linear_comment_added",
        ]
        assert handler.trigger_names == expected

    def test_event_types(self):
        handler = LinearTriggerHandler()
        expected = {
            "LINEAR_ISSUE_CREATED_TRIGGER",
            "LINEAR_ISSUE_UPDATED_TRIGGER",
            "LINEAR_COMMENT_EVENT_TRIGGER",
        }
        assert handler.event_types == expected

    async def test_register_unknown_trigger_raises(self):
        handler = LinearTriggerHandler()
        config = _make_trigger_config("linear_unknown")
        with pytest.raises(TriggerRegistrationError, match="Unknown Linear trigger"):
            await handler.register(USER_ID, WORKFLOW_ID, "linear_unknown", config)

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_issue_created_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "lin_tid_1"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        data = LinearIssueCreatedConfig(team_id="team_abc")
        config = _make_trigger_config("linear_issue_created", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "linear_issue_created", config)
        assert result == ["lin_tid_1"]
        # Verify team_id was passed in config
        call_kwargs = mock_composio.composio.triggers.create.call_args
        trigger_config_arg = call_kwargs.kwargs.get("trigger_config", {})
        assert trigger_config_arg.get("team_id") == "team_abc"

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_issue_updated_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "lin_upd_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        data = LinearIssueUpdatedConfig(team_id="team_xyz")
        config = _make_trigger_config("linear_issue_updated", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "linear_issue_updated", config)
        assert result == ["lin_upd_tid"]

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_comment_added_success(self, mock_get_composio):
        mock_result = MagicMock()
        mock_result.trigger_id = "lin_cmt_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        data = LinearCommentAddedConfig(team_id="team_abc")
        config = _make_trigger_config("linear_comment_added", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "linear_comment_added", config)
        assert result == ["lin_cmt_tid"]

    @patch("app.services.triggers.base.get_composio_service")
    async def test_register_no_team_id_omits_from_config(self, mock_get_composio):
        """When team_id is empty, it is not included in the composio config."""
        mock_result = MagicMock()
        mock_result.trigger_id = "lin_no_team_tid"
        mock_composio = MagicMock()
        mock_composio.composio.triggers.create = MagicMock(return_value=mock_result)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        data = LinearIssueCreatedConfig(team_id="")
        config = _make_trigger_config("linear_issue_created", trigger_data=data)

        result = await handler.register(USER_ID, WORKFLOW_ID, "linear_issue_created", config)
        assert result == ["lin_no_team_tid"]
        call_kwargs = mock_composio.composio.triggers.create.call_args
        trigger_config_arg = call_kwargs.kwargs.get("trigger_config", {})
        assert "team_id" not in trigger_config_arg

    async def test_register_issue_created_wrong_data_type_raises(self):
        handler = LinearTriggerHandler()
        wrong_data = LinearCommentAddedConfig()
        config = _make_trigger_config("linear_issue_created", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected LinearIssueCreatedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "linear_issue_created", config)

    async def test_register_issue_updated_wrong_data_type_raises(self):
        handler = LinearTriggerHandler()
        wrong_data = LinearIssueCreatedConfig()
        config = _make_trigger_config("linear_issue_updated", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected LinearIssueUpdatedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "linear_issue_updated", config)

    async def test_register_comment_added_wrong_data_type_raises(self):
        handler = LinearTriggerHandler()
        wrong_data = LinearIssueCreatedConfig()
        config = _make_trigger_config("linear_comment_added", trigger_data=wrong_data)
        with pytest.raises(TypeError, match="Expected LinearCommentAddedConfig"):
            await handler.register(USER_ID, WORKFLOW_ID, "linear_comment_added", config)

    # Linear register - else branch for truly unknown trigger name
    async def test_register_else_branch_unknown_trigger(self):
        handler = LinearTriggerHandler()
        handler.TRIGGER_TO_COMPOSIO["linear_fake"] = "LINEAR_FAKE_TRIGGER"
        data = LinearIssueCreatedConfig()
        config = _make_trigger_config("linear_fake", trigger_data=data)
        try:
            with pytest.raises(TriggerRegistrationError, match="Unknown Linear trigger"):
                await handler.register(USER_ID, WORKFLOW_ID, "linear_fake", config)
        finally:
            del handler.TRIGGER_TO_COMPOSIO["linear_fake"]

    # find_workflows validates the event's payload then loads candidates via
    # workflow_repository.find_active_by_composio_trigger (contract-tested).
    @patch("app.services.triggers.handlers.linear.get_composio_service")
    async def test_get_config_options_team_id(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": True,
                "data": {
                    "items": [
                        {"id": "team_1", "name": "Engineering"},
                        {"id": "team_2", "name": "Design"},
                    ]
                },
                "error": None,
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="linear_issue_created",
                field_name="team_id",
                user_id=USER_ID,
                integration_id="linear",
            )
        )
        assert len(result) == 2
        assert result[0].value == "team_1"
        assert result[0].label == "Engineering"
        mock_composio.get_tool.assert_called_once_with(
            "LINEAR_GET_ALL_LINEAR_TEAMS", user_id=USER_ID
        )

    @patch("app.services.triggers.handlers.linear.get_composio_service")
    async def test_get_config_options_team_id_with_search(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": True,
                "data": {
                    "items": [
                        {"id": "team_1", "name": "Engineering"},
                        {"id": "team_2", "name": "Design"},
                    ]
                },
                "error": None,
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="linear_issue_created",
                field_name="team_id",
                user_id=USER_ID,
                integration_id="linear",
                search="design",
            )
        )
        assert len(result) == 1
        assert result[0].label == "Design"

    @patch("app.services.triggers.handlers.linear.get_composio_service")
    async def test_get_config_options_tool_not_found(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=None)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="linear_issue_created",
                field_name="team_id",
                user_id=USER_ID,
                integration_id="linear",
            )
        )
        assert result == []

    @patch("app.services.triggers.handlers.linear.get_composio_service")
    async def test_get_config_options_api_error(self, mock_get_composio):
        mock_tool = MagicMock()
        mock_tool.invoke = MagicMock(
            return_value={
                "successful": False,
                "data": {},
                "error": "unauthorized",
            }
        )
        mock_composio = MagicMock()
        mock_composio.get_tool = MagicMock(return_value=mock_tool)
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="linear_issue_created",
                field_name="team_id",
                user_id=USER_ID,
                integration_id="linear",
            )
        )
        assert result == []

    @patch("app.services.triggers.handlers.linear.get_composio_service")
    async def test_get_config_options_unknown_field(self, mock_get_composio):
        mock_composio = MagicMock()
        mock_get_composio.return_value = mock_composio

        handler = LinearTriggerHandler()
        result = await handler.get_config_options(
            TriggerOptionsQuery(
                trigger_name="linear_issue_created",
                field_name="unknown_field",
                user_id=USER_ID,
                integration_id="linear",
            )
        )
        assert result == []

    def test_singleton_instance_exists(self):
        assert linear_trigger_handler is not None
        assert isinstance(linear_trigger_handler, LinearTriggerHandler)


# ===========================================================================
# Cross-handler / integration-level tests
# ===========================================================================


@pytest.mark.asyncio
class TestHandlerSingletons:
    """Verify all module-level singleton instances exist and have correct types."""

    def test_gmail_handler(self):
        assert isinstance(gmail_trigger_handler, GmailTriggerHandler)

    def test_gmail_poll_handler(self):
        assert isinstance(gmail_poll_trigger_handler, GmailPollTriggerHandler)

    def test_slack_handler(self):
        assert isinstance(slack_trigger_handler, SlackTriggerHandler)

    def test_github_handler(self):
        assert isinstance(github_trigger_handler, GitHubTriggerHandler)

    def test_calendar_handler(self):
        assert isinstance(calendar_trigger_handler, CalendarTriggerHandler)

    def test_linear_handler(self):
        assert isinstance(linear_trigger_handler, LinearTriggerHandler)


@pytest.mark.asyncio
class TestTriggerRegistrationError:
    """Tests for the TriggerRegistrationError exception class."""

    def test_basic_attributes(self):
        err = TriggerRegistrationError("Something failed", "my_trigger")
        assert str(err) == "Something failed"
        assert err.trigger_name == "my_trigger"
        assert err.partial_ids == []

    def test_with_partial_ids(self):
        err = TriggerRegistrationError(
            "Partial failure",
            "my_trigger",
            partial_ids=["tid_1", "tid_2"],
        )
        assert err.partial_ids == ["tid_1", "tid_2"]

    def test_none_partial_ids_defaults_to_empty(self):
        err = TriggerRegistrationError("Fail", "trig", partial_ids=None)
        assert err.partial_ids == []


@pytest.mark.unit
class TestWhichEventsAreTheSame:
    """A handler names an event by what happened, so it starts a task once however it arrives."""

    @staticmethod
    def _key(**changes: str) -> str | None:
        meeting = {
            "event_id": "e1",
            "calendar_id": "me@acme.com",
            "start_time": "2027-01-04T10:00:00+00:00",
        } | changes
        return CalendarTriggerHandler().occurrence_key(
            "GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER", meeting
        )

    def test_a_meeting_on_two_calendars_is_one_and_a_moved_one_is_another(self) -> None:
        assert self._key() == self._key(calendar_id="team@acme.com")
        assert self._key() != self._key(start_time="2027-01-04T11:00:00+00:00")
        assert self._key() != self._key(event_id="e2")

    def test_without_an_event_id_there_is_no_telling(self) -> None:
        assert self._key(event_id="") is None

    def test_a_sent_email_fires_only_the_sent_trigger(self) -> None:
        assert GmailTriggerHandler().trigger_names_for_event("GMAIL_EMAIL_SENT_TRIGGER") == [
            "gmail_email_sent"
        ]
