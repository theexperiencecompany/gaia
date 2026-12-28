"""Shared fixtures for unit tests."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
import importlib
import importlib.util
from types import SimpleNamespace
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
from app.core.lazy_loader import providers
from app.db.redis import redis_cache
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflows import workflow_repository
from app.models.work_cancel_models import WorkCancelled
from app.services.conversation import runtime as conversation_runtime_module
from app.services.providers import provider_credentials_service
from tests.conftest import fence_redis_client
from tests.factories import make_config, make_state, make_user
from tests.helpers import (
    CREDENTIAL_STORE_SECRET,
    InMemoryCredentialStore,
    create_fake_llm,
    create_fake_llm_with_tool_calls,
)
from tests.unit.services.conversation.runtime_doubles import Runtime
from tests.workflow_run_ledger import RunLedger, stubbed_run_ledger


@pytest.fixture(autouse=True)
def account_owner() -> Iterator[AsyncMock]:
    """Stand in for the read every entry point asks "is this account being deleted?" with; by default none is."""
    with patch(
        "app.services.account_deletion.lock.user_repository.get", AsyncMock(return_value=None)
    ) as owner:
        yield owner


@pytest.fixture
def origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the deployment a content origin, so links frame their files and sign content URLs."""
    monkeypatch.setattr(
        settings, "LINK_CONTENT_URL_TEMPLATE", "https://{content_id}.u.heygaia.test"
    )
    monkeypatch.setattr(settings, "LINK_CONTENT_SIGNING_KEY", "k" * 32)


@pytest.fixture
def recorded_activity() -> Iterator[AsyncMock]:
    """Stand in for the activity middleware's write, which needs the database; for tests that drive the full app."""
    with patch("app.api.v1.middleware.activity.mark_user_seen", new_callable=AsyncMock) as record:
        yield record


@pytest.fixture
def unlocked() -> Iterator[None]:
    """Let every distributed lock be passed untaken: a real client outlives the test's event loop."""
    with patch("app.utils.redis_lock.redis_cache", SimpleNamespace(redis=None)):
        yield


@pytest.fixture
def run_ledger() -> Iterator[RunLedger]:
    """Stand in for a workflow fire's ledger writes, which need Postgres; for tests that run a fire."""
    with stubbed_run_ledger() as ledger:
        yield ledger


@pytest.fixture(autouse=True)
def _isolate_provider_registry() -> Iterator[None]:
    """Restore the provider registry after each test; one that boots the process registers every real provider."""
    # In place and without monkeypatch: requesting it here would reorder every test's teardown.
    registered = dict(providers._providers)
    auto_init = set(providers._auto_init_providers)
    yield
    providers._providers.clear()
    providers._providers.update(registered)
    providers._auto_init_providers.clear()
    providers._auto_init_providers.update(auto_init)


@pytest.fixture(autouse=True)
def _isolate_stream_registries() -> Iterator[None]:
    # Module-global: a session another test left behind changes what finalize reads.
    stream_session._sessions.clear()
    yield
    stream_session._sessions.clear()


@pytest.fixture
def stored_conversation_source() -> Iterator[AsyncMock]:
    """Answer a conversation's stored surface (Telegram) without the database; set return_value to change it."""
    with patch.object(
        conversation_repository, "get_source", AsyncMock(return_value=ConversationSource.TELEGRAM)
    ) as get_source:
        yield get_source


@pytest.fixture
def stored_conversation_app() -> Iterator[AsyncMock]:
    """Answer which connected app opened a conversation (none) without the database; set return_value to name one.

    The conversation is an ordinary one, never temporary.
    """
    with (
        patch.object(
            conversation_repository, "connected_app_grant_id", AsyncMock(return_value=None)
        ) as opened_by,
        patch.object(conversation_repository, "temporary_kind", AsyncMock(return_value=None)),
    ):
        yield opened_by


@pytest.fixture
def conversation_runtime(monkeypatch: pytest.MonkeyPatch) -> Runtime:
    """Install an in-memory conversation runtime for code that reads the log, restored after the test."""
    runtime = Runtime()
    monkeypatch.setattr(conversation_runtime_module._Installed, "ports", runtime.ports)
    monkeypatch.setattr(conversation_log_repository, "read_log", runtime.read_log)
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
    monkeypatch.setattr(provider_credentials_service, "existing_instance_secret", _secret)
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


@dataclass(frozen=True)
class EventStamps:
    """The last-event stamps a matched trigger event leaves on its workflows and todo watches."""

    workflows: AsyncMock
    todo_watches: AsyncMock


@pytest.fixture(scope="session", autouse=True)
def event_stamps() -> Iterator[EventStamps]:
    """Stand in for the last-event stamps a matched trigger event writes, which need Postgres."""
    # create=True: the regression lane runs these suites against a base without the writers.
    with (
        patch.object(
            workflow_repository, "note_trigger_event", AsyncMock(), create=True
        ) as workflows,
        patch.object(todo_repository, "note_watch_event", AsyncMock(), create=True) as watches,
    ):
        yield EventStamps(workflows=workflows, todo_watches=watches)


@pytest.fixture(scope="session", autouse=True)
def _no_open_question() -> Iterator[None]:
    """Default every run's owner to "its last run asked nothing": the waits live in Postgres. The asking tests patch the same seams."""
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
            "app.services.question_service.questions_sent_to",
            AsyncMock(return_value=[]),
            create=True,
        ),
        patch(
            "app.agents.tools.executor_tool.chat_question_answered",
            AsyncMock(return_value=None),
            create=True,
        ),
        patch(
            "app.services.question_service.questions_asked_in",
            AsyncMock(return_value=[]),
            create=True,
        ),
    ):
        yield


@pytest.fixture(autouse=True)
def _no_real_redis() -> Iterator[None]:
    """Keep the fake Redis when contract tests in the same run turn real services on: cached pages leaked between tests."""
    with patch.object(redis_cache, "redis", fence_redis_client):
        yield


TELL_QUEUE_MODULE = "app.services.conversation.tell_queue"


@pytest.fixture(scope="session", autouse=True)
def _no_real_tell() -> Iterator[None]:
    """Refuse to queue a real tell: a unit test that reaches one leaked a job into the developer's Redis.

    Its own patch, not monkeypatch: an autouse monkeypatch here would outlive a module's own
    autouse fixtures and reorder their teardown.
    """

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a unit test queued a real tell; patch tell_user where it is called")

    # Absent on the regression lane's base revision, which runs this tree against older app code.
    if importlib.util.find_spec(TELL_QUEUE_MODULE) is None:
        yield
        return
    with patch.object(importlib.import_module(TELL_QUEUE_MODULE), "enqueue_worker_job", refuse):
        yield
