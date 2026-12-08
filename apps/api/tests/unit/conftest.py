"""Shared fixtures for unit tests."""

from collections.abc import Iterator
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from loguru import logger as loguru_logger
import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport
from sentry_sdk.types import Event

from app.agents.core.background import session as stream_session
from app.config.feature_flags import FEATURE_FLAGS, FeatureFlag, FeatureStage, UserToggle
from app.config.sentry import init_sentry
from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.db.repositories.conversations import conversation_repository
from app.models.work_cancel_models import WorkCancelled
from app.services.conversation import runtime as conversation_runtime_module
from app.services.providers import provider_credentials_service
from tests.factories import make_config, make_state, make_user
from tests.helpers import (
    CREDENTIAL_STORE_SECRET,
    InMemoryCredentialStore,
    create_fake_llm,
    create_fake_llm_with_tool_calls,
)
from tests.unit.services.conversation.runtime_doubles import Runtime


@pytest.fixture
def origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a content origin, so links frame their files and sign content URLs."""
    monkeypatch.setattr(
        settings, "LINK_CONTENT_URL_TEMPLATE", "https://{content_id}.u.heygaia.test"
    )
    monkeypatch.setattr(settings, "LINK_CONTENT_SIGNING_KEY", "k" * 32)


@pytest.fixture
def recorded_activity() -> Iterator[AsyncMock]:
    """Stand in for the activity middleware's write, which needs Mongo; for tests that drive the full app."""
    with patch("app.api.v1.middleware.activity.mark_user_seen", new_callable=AsyncMock) as record:
        yield record


@pytest.fixture(autouse=True)
def _isolate_stream_registries() -> Iterator[None]:
    # Module-global: a session another test left behind changes what finalize reads.
    stream_session._sessions.clear()
    yield
    stream_session._sessions.clear()


@pytest.fixture
def stored_conversation_source() -> Iterator[AsyncMock]:
    """Answer a conversation's stored surface (Telegram) without Mongo; set return_value to change it."""
    with patch.object(
        conversation_repository, "get_source", AsyncMock(return_value=ConversationSource.TELEGRAM)
    ) as get_source:
        yield get_source


@pytest.fixture
def stored_conversation_app() -> Iterator[AsyncMock]:
    """Answer which connected app opened a conversation (none) without Mongo; set return_value to name one."""
    with patch.object(
        conversation_repository, "connected_app_grant_id", AsyncMock(return_value=None)
    ) as opened_by:
        yield opened_by


@pytest.fixture
def conversation_runtime(monkeypatch: pytest.MonkeyPatch) -> Runtime:
    """Install an in-memory conversation runtime for code that reads the log, restored after the test."""
    runtime = Runtime()
    monkeypatch.setattr(conversation_runtime_module._Installed, "ports", runtime.ports)
    return runtime


class _CapturingTransport(Transport):
    """Keep every error event and transaction the client would send to Sentry, in send order."""

    def __init__(self, options: dict[str, object]) -> None:
        super().__init__(options)
        self.events: list[Event] = []
        self.transactions: list[Event] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)
        transaction = envelope.get_transaction_event()
        if transaction is not None:
            self.transactions.append(transaction)


@pytest.fixture
def sentry_events(_sentry_transport: _CapturingTransport) -> list[Event]:
    """Return the error events the real init_sentry sends, in send order."""
    return _sentry_transport.events


@pytest.fixture
def sentry_transactions(_sentry_transport: _CapturingTransport) -> list[Event]:
    """Return the transactions the real init_sentry sends, in send order."""
    return _sentry_transport.transactions


@pytest.fixture
def _sentry_transport() -> Iterator[_CapturingTransport]:
    """Run the real init_sentry against a transport stub that keeps what it would send."""
    with (
        patch("app.config.sentry.settings.SENTRY_DSN", "https://public@sentry.invalid/1"),
        patch("app.config.sentry._loguru") as sentry_loguru,
    ):
        init_sentry()
    # Re-run the sink registration on the real logger so this fixture owns its handler ids.
    added_sinks = [
        loguru_logger.add(*call.args, **call.kwargs) for call in sentry_loguru.add.call_args_list
    ]
    client = sentry_sdk.get_client()
    transport = _CapturingTransport(client.options)
    client.transport = transport
    yield transport
    for handler_id in added_sinks:
        loguru_logger.remove(handler_id)
    # init_sentry's tags live on the global scope; left there, a later test reads them as its own.
    global_scope = sentry_sdk.get_global_scope()
    global_scope.clear()
    global_scope.set_client(None)


@pytest.fixture
def fake_llm() -> FakeMessagesListChatModel:
    return create_fake_llm(["This is a test response."])


@pytest.fixture
def fake_llm_with_tool_calls() -> FakeMessagesListChatModel:
    tool_call = {
        "name": "test_tool",
        "args": {"query": "test"},
        "id": "call_test123",
        "type": "tool_call",
    }
    return create_fake_llm_with_tool_calls([tool_call, "Final response."])


@pytest.fixture
def mock_mongodb():
    collections = [
        "conversations_collection",
        "users_collection",
        "todos_collection",
        "integrations_collection",
        "user_integrations_collection",
        "workflows_collection",
        "reminders_collection",
        "notes_collection",
        "calendars_collection",
        "files_collection",
        "notifications_collection",
        "feedback_collection",
        "blog_collection",
        "support_collection",
        "payments_collection",
        "subscriptions_collection",
        "plans_collection",
        "skills_collection",
        "bot_sessions_collection",
        "device_tokens_collection",
        "projects_collection",
        "workflow_executions_collection",
        "processed_webhooks_collection",
    ]
    mocks = {}
    for col in collections:
        mock = AsyncMock()
        mocks[col] = mock

    with patch("app.db.mongodb.collections._get_collection") as mock_get_collection:
        collection_mocks = {col: AsyncMock() for col in collections}
        mock_get_collection.side_effect = lambda name: collection_mocks.get(name, AsyncMock())
        yield collection_mocks


@pytest.fixture
def mock_redis():
    with patch("app.db.redis.redis_cache") as mock_cache:
        mock_cache.get = AsyncMock(return_value=None)
        mock_cache.set = AsyncMock()
        mock_cache.delete = AsyncMock()
        mock_cache.redis = MagicMock()
        yield mock_cache


@pytest.fixture
def sample_user() -> dict:
    return make_user()


@pytest.fixture
def sample_state():
    return make_state()


@pytest.fixture
def sample_config() -> dict:
    return make_config()


@pytest.fixture
def selfhost_credential_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemoryCredentialStore]:
    """Boot as self-host with an empty in-memory credential store and no cached resolutions."""
    store = InMemoryCredentialStore()

    async def _secret() -> str:
        return CREDENTIAL_STORE_SECRET

    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(provider_credentials_service, "provider_credentials_repository", store)
    monkeypatch.setattr(provider_credentials_service, "get_instance_secret", _secret)
    saved_snapshot = dict(provider_credentials_service.resolved_configs)
    provider_credentials_service._cache.clear()
    provider_credentials_service.resolved_configs.clear()
    yield store
    provider_credentials_service._cache.clear()
    provider_credentials_service.resolved_configs.clear()
    provider_credentials_service.resolved_configs.update(saved_snapshot)


@pytest.fixture
def logged_stops(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Stand in for the conversation log a Stop is appended to; the runtime suite drives the real one."""
    record = AsyncMock(return_value=WorkCancelled())
    monkeypatch.setattr("app.services.conversation_stop_service.record_user_stop", record)
    return record


@pytest.fixture
def user_toggle_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make AGENT_LAB and TRIGGER_GATES user-facing experiments, off by default, so the user-toggle machinery has flags to run on."""
    toggles = {
        FeatureFlag.AGENT_LAB: UserToggle(
            label="Agent lab",
            description="Run coding agents in your sandbox.",
            stage=FeatureStage.EXPERIMENTAL,
        ),
        FeatureFlag.TRIGGER_GATES: UserToggle(
            label="Trigger gates",
            description="Skip trigger runs a gate rules out.",
            stage=FeatureStage.EXPERIMENTAL,
        ),
    }
    for flag, toggle in toggles.items():
        monkeypatch.setitem(
            FEATURE_FLAGS,
            flag,
            replace(FEATURE_FLAGS[flag], default=lambda: False, user_toggle=toggle),
        )


@pytest.fixture(autouse=True)
def _no_open_question() -> Iterator[None]:
    """Default every run's owner to "its last run asked nothing": the waits live in Mongo. The asking tests patch the same seams."""
    # create=True: the regression lane runs these suites against a base without the seams.
    with (
        patch(
            "app.workers.tasks.tracked_todo_tasks.open_question_of",
            AsyncMock(return_value=None),
            create=True,
        ),
        patch(
            "app.workers.tasks.workflow_tasks.open_question_of",
            AsyncMock(return_value=None),
            create=True,
        ),
        patch(
            "app.workers.tasks.workflow_tasks.take_question_of",
            AsyncMock(return_value=None),
            create=True,
        ),
        patch(
            "app.agents.tools.executor_tool.question_answered_in_chat",
            AsyncMock(return_value=None),
            create=True,
        ),
        patch(
            "app.services.tracked_todo_service.open_todo_questions",
            AsyncMock(return_value={}),
            create=True,
        ),
        patch(
            "app.services.briefing.work.open_todo_questions",
            AsyncMock(return_value={}),
            create=True,
        ),
        patch(
            "app.services.conversation.approval_replies.answer_from_bot_reply",
            AsyncMock(return_value=None),
            create=True,
        ),
        patch(
            "app.services.conversation.approval_replies.awaits_bot_answer",
            AsyncMock(return_value=False),
            create=True,
        ),
    ):
        yield
