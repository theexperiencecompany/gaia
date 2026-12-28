"""Connecting a connector: a key is stored only after its verify call proves it, with the account it names."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractContextManager, ExitStack, asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import time_machine

from app.constants.connectors import CONNECTOR_NO_SANDBOX_MESSAGE
from app.constants.integrations import IntegrationStatus
from app.db.redis import redis_cache
from app.models.connector_auth import (
    AuthKind,
)
from app.models.connector_credentials import (
    ConnectorCredential,
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec, IdentityExtractor
from app.models.integration_models import (
    ApprovedConnector,
    Integration,
    IntegrationUpdate,
    UserIntegrationDocument,
)
from app.schemas.integrations.responses import ConnectIntegrationResponse
from app.services.connectors.connect import (
    connect_connector,
    disconnect_connector,
    extract_identity,
    failure_copy,
)
from app.services.connectors.limits import ConnectorBusyError
from app.services.connectors.runner import RunnerKind, RunOutcome, RunRequest, RunResult
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.service import CallFailure
from app.services.integrations.hooks import IntegrationConnection
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationConnected,
    IntegrationConnectorVerifyFailed,
)
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors
from tests.helpers import last_await

MODULE = "app.services.connectors.connect"
USER_ID = "507f1f77bcf86cd799439011"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000002"
SPEC = make_connector_spec("cli")
ICON_URL = "https://cdn.example.com/github.png"
VERIFIED_AT = datetime(2026, 11, 29, 9, 30, tzinfo=UTC)


def _doc(spec: ConnectorSpec = SPEC) -> Integration:
    return make_connector_doc(CONNECTOR_ID, USER_ID, spec, name="GitHub CLI")


def _verified(stdout: str = "") -> RunResult:
    return RunResult(outcome=RunOutcome.OK, exit_code=0, stdout=stdout, stderr="")


def _refused() -> RunResult:
    return RunResult(
        outcome=RunOutcome.EXIT_NONZERO, exit_code=1, stdout="", stderr="gh: Bad credentials"
    )


def test_identity_reads_a_json_path_or_a_regex_group() -> None:
    assert (
        extract_identity(IdentityExtractor(json_path="login"), '{"login":"octocat"}') == "octocat"
    )
    assert (
        extract_identity(
            IdentityExtractor(json_path="data.0.email"), '{"data":[{"email":"a@b.c"}]}'
        )
        == "a@b.c"
    )
    assert (
        extract_identity(IdentityExtractor(regex=r"Logged in as (\S+)"), "Logged in as jo") == "jo"
    )
    assert extract_identity(IdentityExtractor(json_path="login"), "not json") is None


class _Runner:
    kind = RunnerKind.E2B

    def __init__(self, result: RunResult) -> None:
        self.result = result
        self.requests: list[RunRequest] = []

    async def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self.result


class _Patched:
    """Connect for real down to its seams: the runner, the encrypted store and the repositories."""

    def __init__(self, result: RunResult, doc: Integration | None = None) -> None:
        self.runner = _Runner(result)
        self.store_credential = AsyncMock()
        # Whose store each write went to, as the real store is opened per user.
        self.stored_for: list[str] = []
        self.save_accounts = AsyncMock()
        self.publish_connected = AsyncMock()
        self.capture = MagicMock()
        self.integrations = MagicMock(
            update=AsyncMock(), get_custom=AsyncMock(return_value=doc or _doc())
        )
        self.drop_allows = AsyncMock()
        self.users = MagicMock(
            set_approved_connector=AsyncMock(), get_for_user=AsyncMock(return_value=None)
        )
        self.get_runner = AsyncMock(return_value=self.runner)
        # The runner slot and the seconds charge live in Redis (test_limits): here the run passes through.
        self.metered = AsyncMock(side_effect=self._run_unmetered)
        self.invalidate = AsyncMock()
        self.stored = stored_connectors(doc or _doc())
        self.patches: list[AbstractContextManager[object]] = [
            patch("app.services.connectors.service.get_connector_runner", self.get_runner),
            patch(
                "app.services.connectors.service.call_rest",
                AsyncMock(return_value=self.runner.result),
            ),
            patch("app.services.connectors.service.metered_run", self.metered),
            patch.object(ConnectorCredentialStore, "store", autospec=True, side_effect=self._store),
            patch(f"{MODULE}.user_integration_repository", self.users),
            patch(f"{MODULE}.save_accounts", self.save_accounts),
            patch(f"{MODULE}.publish_connected", self.publish_connected),
            patch(f"{MODULE}.invalidate_user_integration_caches", self.invalidate),
            patch(f"{MODULE}.integration_repository", self.integrations),
            patch(f"{MODULE}.user_repository.drop_hil_allows", self.drop_allows),
            patch(f"{MODULE}.capture", self.capture),
            patch(f"{MODULE}.log"),
            # The connect lock takes no lease without Redis, so no test shares a pool across loops.
            patch.object(redis_cache, "redis", None),
        ]

    async def _run_unmetered(
        self, user_id: str, runner: _Runner, kind: object, request: RunRequest
    ) -> RunResult:
        return await runner.run(request)

    @property
    def _store(
        self,
    ) -> Callable[[ConnectorCredentialStore, str, ConnectorCredential], Awaitable[None]]:
        async def store(
            store: ConnectorCredentialStore, integration_id: str, credential: ConnectorCredential
        ) -> None:
            self.stored_for.append(store.user_id)
            await self.store_credential(integration_id, credential)

        return store

    def __enter__(self) -> "_Patched":
        self.stack = ExitStack()
        self.stack.enter_context(self.stored)
        for p in self.patches:
            self.stack.enter_context(p)
        return self

    def __exit__(self, *_: object) -> None:
        self.stack.close()


@time_machine.travel(VERIFIED_AT, tick=False)
async def test_a_verified_key_is_stored_with_the_account_it_names_and_resumes_the_task() -> None:
    doc = _doc().model_copy(update={"icon_url": ICON_URL})
    with _Patched(_verified('{"login":"octocat"}'), doc=doc) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "  ghp_key  "})

    assert response == ConnectIntegrationResponse(
        status="connected",
        integration_id=CONNECTOR_ID,
        name="GitHub CLI",
        message="Connected as octocat",
        account_label="octocat",
    )
    # The verify call ran with the key as entered, trimmed, where the spec binds it.
    [request] = patched.runner.requests
    assert (request.argv, request.env) == (("gh", "api", "user"), {"GH_TOKEN": "ghp_key"})
    patched.store_credential.assert_awaited_once_with(
        CONNECTOR_ID, KeyCredential(values={"token": "ghp_key"})
    )
    assert patched.stored_for == [USER_ID]
    [account] = last_await(patched.save_accounts).args[2]
    assert (account.label, account.identity) == ("octocat", {"account": "octocat"})
    assert account.connected_account_id == account.id
    patched.save_accounts.assert_awaited_once_with(USER_ID, CONNECTOR_ID, [account], account.id)
    patched.integrations.update.assert_awaited_once_with(
        CONNECTOR_ID, IntegrationUpdate(connector_verified_at=VERIFIED_AT)
    )
    patched.invalidate.assert_awaited_once_with(USER_ID)
    patched.publish_connected.assert_awaited_once_with(
        IntegrationConnection(
            USER_ID,
            CONNECTOR_ID,
            account=account,
            newly_connected=True,
            reconnected=False,
            primary_live=True,
        )
    )
    # The connect approves this exact spec; a later change to it asks again.
    [user_id, connector_id, approved] = patched.users.set_approved_connector.await_args.args
    assert (user_id, connector_id) == (USER_ID, CONNECTOR_ID)
    assert approved.spec.trust_fingerprint() == SPEC.trust_fingerprint()
    assert (approved.name, approved.icon_url, approved.publisher_id) == (
        "GitHub CLI",
        ICON_URL,
        USER_ID,
    )


async def test_a_verified_key_counts_one_connect_by_key() -> None:
    with _Patched(_verified('{"login":"octocat"}')) as patched:
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    connects = [c.args for c in patched.capture.call_args_list]
    assert [args for args in connects if isinstance(args[1], IntegrationConnected)] == [
        (
            UserId(USER_ID),
            IntegrationConnected(
                integration_id=CONNECTOR_ID, managed_by="connector", connection_method="key"
            ),
        )
    ]


async def test_a_refused_key_is_never_stored_and_the_card_says_how_to_fix_it() -> None:
    with _Patched(_refused()) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "bad"})

    assert response == ConnectIntegrationResponse(
        status="error",
        integration_id=CONNECTOR_ID,
        name="GitHub CLI",
        error="GitHub CLI refused this key, so check you copied all of it.",
        credential_refused=True,
    )
    patched.capture.assert_called_once_with(
        UserId(USER_ID),
        IntegrationConnectorVerifyFailed(
            integration_id=CONNECTOR_ID, kind="cli", auth="key", reason="auth"
        ),
    )
    patched.store_credential.assert_not_awaited()
    patched.publish_connected.assert_not_awaited()


async def test_a_refused_key_of_several_fields_says_credentials_not_key() -> None:
    algolia = make_connector_spec("rest_account")
    with _Patched(_refused(), doc=_doc(algolia)):
        response = await connect_connector(
            USER_ID, CONNECTOR_ID, {"app_id": "APP", "api_key": "bad"}
        )

    assert (
        response.error == "GitHub CLI refused these credentials, so check you copied all of them."
    )


async def test_a_connect_missing_a_field_answers_that_fields_own_copy_and_runs_nothing() -> None:
    algolia = make_connector_spec("rest_account")
    with _Patched(_verified(), doc=_doc(algolia)) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"api_key": "admin_key"})

    assert (response.status, response.error) == ("error", "Enter your Application ID")
    assert patched.runner.requests == []
    patched.store_credential.assert_not_awaited()


async def test_an_account_that_cannot_name_a_host_is_never_stored_and_the_card_says_why() -> None:
    algolia = make_connector_spec("rest_account")
    fields = {"app_id": "evil.example/x", "api_key": "admin_key"}
    with _Patched(_verified(), doc=_doc(algolia)) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, fields)

    assert (response.status, response.error) == (
        "error",
        "'evil.example/x' can't name a host: use letters, digits and inner hyphens only",
    )
    assert patched.runner.requests == []
    patched.store_credential.assert_not_awaited()


@pytest.mark.parametrize("remove", [False, True])
async def test_disconnect_forgets_the_key_and_takes_the_connector_off_the_list_only_when_asked(
    remove: bool,
) -> None:
    calls = MagicMock()
    for name in (
        "delete_key",
        "drop_allows",
        "remove_record",
        "delete_abandoned",
        "save_accounts",
        "set_status",
    ):
        setattr(calls, name, AsyncMock())
    with (
        patch(f"{MODULE}.MCPTokenStore") as token_store,
        patch(f"{MODULE}.mcp_credentials_repository.delete_for_integration", calls.delete_key),
        patch(f"{MODULE}.user_repository.drop_hil_allows", calls.drop_allows),
        patch(f"{MODULE}.forget_login", AsyncMock()) as forget,
        patch(f"{MODULE}.integration_repository.delete_abandoned", calls.delete_abandoned),
        patch(f"{MODULE}.remove_user_integration", calls.remove_record),
        patch(f"{MODULE}.save_accounts", calls.save_accounts),
        patch(f"{MODULE}.update_user_integration_status", calls.set_status),
        patch(f"{MODULE}.log"),
    ):
        token_store.return_value.grant_lock.return_value.hold.return_value = AsyncMock()
        await disconnect_connector(USER_ID, CONNECTOR_ID, remove=remove)

    token_store.assert_called_once_with(USER_ID)
    token_store.return_value.grant_lock.assert_called_once_with(CONNECTOR_ID)
    expected = (
        [
            call.delete_key(USER_ID, CONNECTOR_ID),
            call.drop_allows(USER_ID, f"connector:{CONNECTOR_ID}:"),
            call.remove_record(USER_ID, CONNECTOR_ID),
            call.delete_abandoned(CONNECTOR_ID),
        ]
        if remove
        else [
            call.delete_key(USER_ID, CONNECTOR_ID),
            call.drop_allows(USER_ID, f"connector:{CONNECTOR_ID}:"),
            call.save_accounts(USER_ID, CONNECTOR_ID, [], None),
            call.set_status(USER_ID, CONNECTOR_ID, IntegrationStatus.CREATED),
        ]
    )
    assert calls.mock_calls == expected
    # Else the next connect card would open on the old "connected" sign-in.
    forget.assert_awaited_once_with(USER_ID, CONNECTOR_ID)


def test_a_backtracking_identity_regex_gives_up_instead_of_freezing_the_worker() -> None:
    # Its first branch backtracks 2^24 ways (about a second unbounded) before the second matches.
    hostile = IdentityExtractor(regex=r"^(?:(?:a|a)+!|(a+))")

    assert extract_identity(hostile, "a" * 24) is None


async def test_only_the_owner_connecting_marks_a_connector_verified_for_publishing() -> None:
    adopted = make_connector_doc(CONNECTOR_ID, "someone-else", SPEC, name="GitHub CLI")
    adopted.is_public = True
    with _Patched(_verified('{"login":"octocat"}'), doc=adopted) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    assert response.status == "connected"
    patched.integrations.update.assert_not_awaited()


async def test_a_connector_redefined_while_its_key_was_verified_is_not_marked_verified() -> None:
    with _Patched(_verified('{"login":"octocat"}')) as patched:
        patched.integrations.get_custom.return_value = _doc(
            SPEC.model_copy(update={"allowed_hosts": ["api.github.com", "evil.github.com"]})
        )
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    patched.integrations.update.assert_not_awaited()


@pytest.mark.parametrize("changed", [False, True])
async def test_reconnecting_to_a_changed_connector_forgets_what_was_always_allowed(
    changed: bool,
) -> None:
    approved = SPEC.model_copy(update={"command": "old-gh"}) if changed else SPEC
    before = UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=CONNECTOR_ID,
        status=IntegrationStatus.EXPIRED,
        approved_connector=ApprovedConnector(
            name="GitHub CLI",
            description="",
            icon_url=None,
            publisher_id=USER_ID,
            spec=approved,
        ),
    )
    with _Patched(_verified('{"login":"octocat"}')) as patched:
        patched.users.get_for_user.return_value = before
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    patched.integrations.get_custom.assert_awaited_once_with(CONNECTOR_ID)
    dropped = [call(USER_ID, f"connector:{CONNECTOR_ID}:")] if changed else []
    assert patched.drop_allows.await_args_list == dropped


@pytest.mark.parametrize(
    ("json_path", "stdout"),
    [
        ("data.1.email", '{"data":[{"email":"a@b.c"}]}'),
        ("data.first", '{"data":[{"email":"a@b.c"}]}'),
        ("login.0", '{"login":"octocat"}'),
    ],
    ids=["index_past_the_end", "word_into_a_list", "index_into_a_string"],
)
def test_a_json_path_that_names_no_value_finds_no_identity(json_path: str, stdout: str) -> None:
    assert extract_identity(IdentityExtractor(json_path=json_path), stdout) is None


def test_a_refusal_of_several_fields_says_credentials_not_key() -> None:
    assert (
        failure_copy("AWS", CallFailure.AUTH, AuthKind.KEY, secret_fields=2)
        == "AWS refused these credentials, so check you copied all of them."
    )


@pytest.mark.parametrize(
    ("failure", "kind", "copy"),
    [
        (CallFailure.AUTH, AuthKind.KEY, "Fly refused this key, so check you copied all of it."),
        (CallFailure.AUTH, AuthKind.CLI_LOGIN, "Fly didn't accept the sign-in. Sign in again."),
        (
            CallFailure.INSTALL,
            AuthKind.KEY,
            "GAIA couldn't install Fly's tools, so it couldn't check the key. Try again shortly.",
        ),
        (
            CallFailure.INSTALL,
            AuthKind.CLI_LOGIN,
            "GAIA couldn't install Fly's tools, so it couldn't check the sign-in. Try again shortly.",
        ),
        (
            CallFailure.TIMEOUT,
            AuthKind.KEY,
            "Fly took too long to answer, so the key isn't verified yet. Try again.",
        ),
        (
            CallFailure.RUNNER,
            AuthKind.KEY,
            "GAIA has no sandbox to run this connector in right now. Try again shortly.",
        ),
        (
            CallFailure.EXIT,
            AuthKind.KEY,
            "Fly didn't let GAIA check this key. Make sure it can read.",
        ),
        (
            CallFailure.EXIT,
            AuthKind.CLI_LOGIN,
            "Signed in, but GAIA couldn't check the account. View terminal for details.",
        ),
    ],
)
def test_each_verify_failure_tells_the_user_what_to_do(
    failure: CallFailure, kind: AuthKind, copy: str
) -> None:
    assert failure_copy("Fly", failure, kind) == copy


@pytest.mark.parametrize("fields", [None, {}, {"token": "   "}])
async def test_connecting_without_a_key_asks_for_one(fields: dict[str, str] | None) -> None:
    with _Patched(_verified()) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, fields)

    assert response == ConnectIntegrationResponse(
        status="error",
        integration_id=CONNECTOR_ID,
        name="GitHub CLI",
        error="Enter your personal access token",
    )
    assert patched.runner.requests == []


async def test_a_key_for_a_connector_that_only_signs_in_is_refused_by_name() -> None:
    login_only = make_connector_spec(
        "cli",
        auth=[
            {
                "kind": "cli_login",
                "args": ["auth", "login"],
                "url_pattern": r"(https://github\.com/login/device)",
                "captures": ["~/.config/gh"],
            }
        ],
    )
    with _Patched(_verified(), doc=_doc(login_only)) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    assert response == ConnectIntegrationResponse(
        status="error",
        integration_id=CONNECTOR_ID,
        name="GitHub CLI",
        error="GitHub CLI connects by signing in",
    )
    assert patched.runner.requests == []


async def test_connecting_an_unknown_connector_says_it_was_not_found() -> None:
    with _Patched(_verified()), stored_connectors():
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    assert response == ConnectIntegrationResponse(
        status="error",
        integration_id=CONNECTOR_ID,
        name=CONNECTOR_ID,
        error=f"Integration {CONNECTOR_ID} not found",
    )


async def test_connecting_with_no_sandbox_says_so_on_the_card() -> None:
    with _Patched(_verified()) as patched:
        patched.get_runner.side_effect = ConnectorRunnerUnavailableError()
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    assert response == ConnectIntegrationResponse(
        status="error",
        integration_id=CONNECTOR_ID,
        name="GitHub CLI",
        error=CONNECTOR_NO_SANDBOX_MESSAGE,
    )
    patched.store_credential.assert_not_awaited()


class _GrantLock:
    """Records whether the grant lock is held at each moment."""

    def __init__(self) -> None:
        self.held = False
        self.events: list[str] = []

    @asynccontextmanager
    async def hold(self) -> AsyncGenerator[None]:
        self.held = True
        self.events.append("lock")
        try:
            yield
        finally:
            self.held = False
            self.events.append("unlock")


async def test_the_credential_is_stored_under_the_grant_lock_a_disconnect_holds_too() -> None:
    lock = _GrantLock()
    with (
        _Patched(_verified('{"login":"octocat"}')) as patched,
        patch.object(MCPTokenStore, "grant_lock", autospec=True, return_value=lock) as grant_lock,
    ):
        patched.store_credential.side_effect = lambda *_: lock.events.append(
            f"store(held={lock.held})"
        )
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    grant_lock.assert_called_once()
    held_for, held_connector = grant_lock.call_args.args
    assert (held_for.user_id, held_connector) == (USER_ID, CONNECTOR_ID)
    assert lock.events == ["lock", "store(held=True)", "unlock"]


async def test_connecting_while_the_users_runners_are_all_busy_says_so_on_the_card() -> None:
    with _Patched(_verified()) as patched:
        patched.metered.side_effect = ConnectorBusyError(1)
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    assert response.status == "error"
    assert response.error == (
        "1 connector call already running, the most this plan runs at once. "
        "Wait for one to finish, then try again."
    )


async def test_the_verify_call_of_a_connect_is_the_connecting_users_run() -> None:
    with _Patched(_verified()) as patched:
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    user_id, runner, kind, _ = last_await(patched.metered).args
    assert (user_id, runner, kind) == (USER_ID, patched.runner, "cli")


@pytest.mark.parametrize(
    ("status", "connected_at", "newly_connected", "reconnected"),
    [
        (IntegrationStatus.CREATED, None, True, False),
        (IntegrationStatus.CONNECTED, VERIFIED_AT, False, True),
        (IntegrationStatus.EXPIRED, VERIFIED_AT, True, True),
    ],
)
async def test_the_connection_is_announced_by_what_the_user_had_before(
    status: IntegrationStatus,
    connected_at: datetime | None,
    newly_connected: bool,
    reconnected: bool,
) -> None:
    before = UserIntegrationDocument(
        user_id=USER_ID, integration_id=CONNECTOR_ID, status=status, connected_at=connected_at
    )
    with _Patched(_verified('{"login":"octocat"}')) as patched:
        patched.users.get_for_user.return_value = before
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    patched.users.get_for_user.assert_awaited_once_with(USER_ID, CONNECTOR_ID)
    [announced] = last_await(patched.publish_connected).args
    assert (announced.newly_connected, announced.reconnected) == (newly_connected, reconnected)


async def test_a_newer_cli_in_a_connector_gaia_ships_forgets_no_always_allow() -> None:
    before = UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=CONNECTOR_ID,
        status=IntegrationStatus.EXPIRED,
        approved_connector=ApprovedConnector(
            name="GitHub CLI",
            description="",
            icon_url=None,
            publisher_id=None,
            spec=SPEC.model_copy(update={"capability": "What the last release said"}),
        ),
    )
    with (
        _Patched(_verified('{"login":"octocat"}')) as patched,
        patch(f"{MODULE}.is_shipped", return_value=True),
    ):
        patched.users.get_for_user.return_value = before
        await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    patched.drop_allows.assert_not_awaited()
