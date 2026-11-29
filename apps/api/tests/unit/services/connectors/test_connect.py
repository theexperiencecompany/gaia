"""Connecting a connector: a key is stored only after its verify call proves it, with the account it names."""

from unittest.mock import AsyncMock, MagicMock, patch

from app.models.connector_auth import KeyCredential, dump_credential
from app.models.connector_models import ConnectorSpec, IdentityExtractor
from app.models.integration_models import Integration
from app.services.connectors.connect import (
    connect_connector,
    disconnect_connector,
    extract_identity,
)
from app.services.connectors.runner import RunOutcome, RunRequest, RunResult
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors

MODULE = "app.services.connectors.connect"
USER_ID = "507f1f77bcf86cd799439011"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000002"
SPEC = make_connector_spec("cli")
ICON_URL = "https://cdn.example.com/github.png"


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
        self.store_bearer_token = AsyncMock()
        self.save_accounts = AsyncMock()
        self.publish_connected = AsyncMock()
        self.capture = MagicMock()
        self.integrations = MagicMock(update=AsyncMock())
        self.users = MagicMock(set_approved_connector=AsyncMock())
        self.stored = stored_connectors(doc or _doc())
        self.patches = [
            patch(
                "app.services.connectors.service.get_connector_runner",
                AsyncMock(return_value=self.runner),
            ),
            patch.object(MCPTokenStore, "store_bearer_token", self.store_bearer_token),
            patch(f"{MODULE}.user_integration_repository", self.users),
            patch(f"{MODULE}.save_accounts", self.save_accounts),
            patch(f"{MODULE}.publish_connected", self.publish_connected),
            patch(f"{MODULE}.invalidate_user_integration_caches", AsyncMock()),
            patch(f"{MODULE}.integration_repository", self.integrations),
            patch(f"{MODULE}.capture", self.capture),
            patch(f"{MODULE}.log"),
        ]

    def __enter__(self) -> "_Patched":
        self.stored.__enter__()
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *_: object) -> None:
        for p in self.patches:
            p.stop()
        self.stored.__exit__(None, None, None)


async def test_a_verified_key_is_stored_with_the_account_it_names_and_resumes_the_task() -> None:
    doc = _doc().model_copy(update={"icon_url": ICON_URL})
    with _Patched(_verified('{"login":"octocat"}'), doc=doc) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "  ghp_key  "})

    assert (response.status, response.account_label) == ("connected", "octocat")
    # The verify call ran with the key as entered, trimmed, where the spec binds it.
    assert patched.runner.requests[0].env == {"GH_TOKEN": "ghp_key"}
    patched.store_bearer_token.assert_awaited_once_with(
        CONNECTOR_ID, dump_credential(KeyCredential(values={"token": "ghp_key"}))
    )
    [account] = patched.save_accounts.await_args.args[2]
    assert account.label == "octocat"
    patched.publish_connected.assert_awaited_once_with(USER_ID, CONNECTOR_ID)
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

    assert response.status == "error"
    assert "refused" in (response.error or "")
    # The card's own key link already names the page; the error stays one short sentence.
    assert "https://" not in (response.error or "")
    assert (response.error or "").count(". ") == 0
    patched.store_bearer_token.assert_not_awaited()
    patched.publish_connected.assert_not_awaited()


async def test_a_connect_missing_a_field_answers_that_fields_own_copy_and_runs_nothing() -> None:
    algolia = make_connector_spec("rest_account")
    with _Patched(_verified(), doc=_doc(algolia)) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"api_key": "admin_key"})

    assert (response.status, response.error) == ("error", "Enter your Application ID")
    assert patched.runner.requests == []
    patched.store_bearer_token.assert_not_awaited()


async def test_an_account_that_cannot_name_a_host_is_never_stored_and_the_card_says_why() -> None:
    algolia = make_connector_spec("rest_account")
    fields = {"app_id": "evil.example/x", "api_key": "admin_key"}
    with _Patched(_verified(), doc=_doc(algolia)) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, fields)

    assert response.status == "error"
    assert "can't name a host" in (response.error or "")
    assert patched.runner.requests == []
    patched.store_bearer_token.assert_not_awaited()


async def test_disconnect_forgets_the_key_and_the_account() -> None:
    store = MagicMock(delete_credentials=AsyncMock())
    save_accounts = AsyncMock()
    with (
        patch(f"{MODULE}.MCPTokenStore", MagicMock(return_value=store)),
        patch(f"{MODULE}.save_accounts", save_accounts),
        patch(f"{MODULE}.log"),
    ):
        await disconnect_connector(USER_ID, CONNECTOR_ID)

    store.delete_credentials.assert_awaited_once_with(CONNECTOR_ID)
    save_accounts.assert_awaited_once_with(USER_ID, CONNECTOR_ID, [], None)


def test_a_backtracking_identity_regex_gives_up_instead_of_freezing_the_worker() -> None:
    hostile = IdentityExtractor(regex=r"^(a+)+$")

    assert extract_identity(hostile, "a" * 5000 + "!") is None


async def test_only_the_owner_connecting_marks_a_connector_verified_for_publishing() -> None:
    adopted = make_connector_doc(CONNECTOR_ID, "someone-else", SPEC, name="GitHub CLI")
    adopted.is_public = True
    with _Patched(_verified('{"login":"octocat"}'), doc=adopted) as patched:
        response = await connect_connector(USER_ID, CONNECTOR_ID, {"token": "ghp_key"})

    assert response.status == "connected"
    patched.integrations.update.assert_not_awaited()
