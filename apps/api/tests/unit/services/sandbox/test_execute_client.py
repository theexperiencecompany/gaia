"""execute_client — the bash-driven code-mode env: seeded client, scoped token."""

from collections.abc import Iterator
import json
import re
import types
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.config.settings import settings
from app.constants.execute import (
    SANDBOX_CLIENT_DIR,
    SANDBOX_EXECUTE_CLIENT_TIMEOUT_BUFFER_SECONDS,
    SANDBOX_EXECUTE_TOKEN_TTL_BUFFER_SECONDS,
    SANDBOX_SCHEMA_CACHE_TTL_SECONDS,
)
from app.constants.llm import TOOL_EXECUTION_TIMEOUT_SECONDS
from app.models.execute_models import AllowedEffect
from app.services.sandbox import execute_client
from app.services.sandbox.execute_client import (
    APP_RUN_LAYOUT,
    WORKSPACE_LAYOUT,
    SandboxLayout,
    agent_run_grant,
    mint_execute_env,
    sandbox_execute_enabled,
    seed_execute_client,
)
from app.services.sandbox.execute_token import SandboxExecuteClaims, verify_sandbox_token

SECRET = "unit-test-secret-0123456789abcdef0123456789abcdef"
URL = "https://api.test/api/v1/sandbox/execute"
CONFIG: RunnableConfig = {"configurable": {"user_id": "u1", "stream_id": "s1"}}


@pytest.fixture(autouse=True)
def _configured() -> Iterator[None]:
    with (
        patch.object(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", SECRET),
        patch.object(settings, "SANDBOX_EXECUTE_CALLBACK_URL", URL),
    ):
        yield


@pytest.mark.unit
class TestExecuteClient:
    def test_enabled_requires_both_settings(self) -> None:
        assert sandbox_execute_enabled() is True
        with patch.object(settings, "SANDBOX_EXECUTE_CALLBACK_URL", None):
            assert sandbox_execute_enabled() is False
        with patch.object(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", None):
            assert sandbox_execute_enabled() is False

    @pytest.mark.parametrize("layout", [WORKSPACE_LAYOUT, APP_RUN_LAYOUT], ids=["agent", "app"])
    async def test_seed_writes_client_into_the_layouts_client_dir(
        self, layout: SandboxLayout
    ) -> None:
        sbx = AsyncMock()
        await seed_execute_client(sbx, layout)
        path, source = sbx.files.write.await_args.args
        assert path == f"{layout.client_dir}/gaia.py"
        assert "def execute(" in source
        assert "def schema(" in source
        assert "GAIA_EXECUTE_TOKEN" in source
        assert f'_TOOL_DOCS_DIR = "{layout.tool_docs_dir}"' in source
        assert f"_SCHEMA_CACHE_TTL_SECONDS = {SANDBOX_SCHEMA_CACHE_TTL_SECONDS}" in source

    def test_the_app_layout_keeps_everything_off_the_users_workspace(self) -> None:
        assert SANDBOX_CLIENT_DIR.startswith("/workspace/")
        for path in (
            APP_RUN_LAYOUT.client_dir,
            APP_RUN_LAYOUT.tool_docs_dir,
            APP_RUN_LAYOUT.workdir,
            APP_RUN_LAYOUT.runs_dir,
        ):
            assert not path.startswith("/workspace")

    def test_env_carries_url_token_and_pythonpath(self) -> None:
        grant = agent_run_grant(
            CONFIG, user_id="u1", run_id="run-abc", scoped_tool_names=["GMAIL_SEND_EMAIL"]
        ).model_copy(update={"sandbox_id": "sbx-9"})
        env = mint_execute_env(grant, command_timeout_seconds=120, layout=WORKSPACE_LAYOUT)
        assert env["GAIA_EXECUTE_URL"] == URL
        assert env["GAIA_SCHEMA_URL"] == "https://api.test/api/v1/sandbox/tool-schema"
        assert env["PYTHONPATH"] == SANDBOX_CLIENT_DIR
        claims = verify_sandbox_token(env["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims)
        assert claims.user_id == "u1"
        assert claims.run_id == "run-abc"
        assert claims.stream_id == "s1"
        assert claims.sandbox_id == "sbx-9"
        # The caller's tool space travels in the token — the route has no other
        # way to confine a sandbox call the way the in-graph proxy confines one.
        assert claims.scoped_tool_names == ["GMAIL_SEND_EMAIL"]

    @pytest.mark.parametrize(
        ("read_only", "effect"),
        [(True, AllowedEffect.READ_ONLY), (False, AllowedEffect.READ_WRITE)],
    )
    def test_an_agent_runs_grant_may_do_what_the_run_may_do(
        self, read_only: bool, effect: AllowedEffect
    ) -> None:
        config: RunnableConfig = {"configurable": {"user_id": "u1", "read_only": read_only}}
        grant = agent_run_grant(config, user_id="u1", run_id="r", scoped_tool_names=None)
        assert grant.effect is effect

    def test_an_apps_read_only_run_carries_that_restriction_into_its_grant(self) -> None:
        config: RunnableConfig = {"configurable": {"user_id": "u1", "apps_read_only": True}}
        grant = agent_run_grant(config, user_id="u1", run_id="r", scoped_tool_names=None)
        assert grant.apps_read_only is True

    def test_token_ttl_is_bounded_to_the_command_timeout(self) -> None:
        import time

        grant = agent_run_grant(CONFIG, user_id="u1", run_id="run-abc", scoped_tool_names=None)
        env = mint_execute_env(grant, command_timeout_seconds=30, layout=WORKSPACE_LAYOUT)
        claims = verify_sandbox_token(env["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims)
        remaining = claims.exp - int(time.time())
        assert remaining <= 30 + SANDBOX_EXECUTE_TOKEN_TTL_BUFFER_SECONDS
        assert remaining > 30


def _load_client(tmp_path, ttl: int = 900):
    """Render the real client through production's own substitution, with an isolated tool-docs dir.

    Rendering it here instead would silently stop testing the shipped client the next time a
    placeholder is added.
    """
    source = execute_client.render_sandbox_client_source(
        tool_docs_dir=str(tmp_path), schema_cache_ttl_seconds=ttl
    )
    module = types.ModuleType("gaia_under_test")
    exec(source, module.__dict__)  # noqa: S102 -- executing our own template is the test subject
    return module


@pytest.mark.unit
class TestSandboxSchemaLookup:
    def test_schema_fetches_once_then_serves_from_the_file_cache(self, tmp_path) -> None:
        gaia = _load_client(tmp_path)
        calls: list[dict] = []

        def fake_post(url_env: str, payload: dict) -> dict:
            calls.append(payload)
            return {"tool_name": payload["tool_name"], "input_schema": {"type": "object"}}

        gaia._post = fake_post
        first = gaia.schema("GMAIL_FETCH_EMAILS")
        second = gaia.schema("GMAIL_FETCH_EMAILS")
        assert first == second
        assert len(calls) == 1  # the second read came from the file
        cached = json.loads((tmp_path / "GMAIL_FETCH_EMAILS.json").read_text())
        assert cached == first

    def test_a_stale_cache_file_is_refetched(self, tmp_path) -> None:
        gaia = _load_client(tmp_path, ttl=0)
        calls: list[dict] = []

        def fake_post(url_env: str, payload: dict) -> dict:
            calls.append(payload)
            return {"tool_name": payload["tool_name"]}

        gaia._post = fake_post
        gaia.schema("T")
        gaia.schema("T")
        assert len(calls) == 2


@pytest.mark.unit
class TestSandboxExecuteCall:
    def _posted(self, tmp_path, *args: object, **kwargs: object) -> dict:
        gaia = _load_client(tmp_path)
        sent: list[dict] = []

        def fake_post(url_env: str, payload: dict) -> dict:
            sent.append(payload)
            return {"ok": True, "output": {"id": "todo-1"}}

        gaia._post = fake_post
        gaia.execute(*args, **kwargs)
        [payload] = sent
        return payload

    def test_a_retry_sends_the_idempotency_key_it_was_given(self, tmp_path) -> None:
        payload = self._posted(tmp_path, "create_todo", {"title": "a"}, idempotency_key="k-1")

        assert payload == {
            "tool_name": "create_todo",
            "data": {"title": "a"},
            "idempotency_key": "k-1",
        }

    def test_a_call_without_a_key_sends_none(self, tmp_path) -> None:
        payload = self._posted(tmp_path, "create_todo", {"title": "a"})

        assert payload == {"tool_name": "create_todo", "data": {"title": "a"}}


@pytest.mark.unit
class TestClientTimeoutOutlivesTheHost:
    def test_the_client_waits_longer_than_the_host_bound(self, tmp_path) -> None:
        """The host must always be the one that gives up."""
        gaia = _load_client(tmp_path)
        assert gaia._REQUEST_TIMEOUT_SECONDS > TOOL_EXECUTION_TIMEOUT_SECONDS

    @pytest.mark.parametrize("layout", [WORKSPACE_LAYOUT, APP_RUN_LAYOUT], ids=["agent", "app"])
    async def test_the_shipped_client_carries_the_same_bound(self, layout: SandboxLayout) -> None:
        """The seeded source is what actually runs in the sandbox — an unsubstituted placeholder there is a NameError on the first tool call."""
        sbx = AsyncMock()
        await seed_execute_client(sbx, layout)
        _, source = sbx.files.write.await_args.args
        expected = TOOL_EXECUTION_TIMEOUT_SECONDS + SANDBOX_EXECUTE_CLIENT_TIMEOUT_BUFFER_SECONDS
        assert f"_REQUEST_TIMEOUT_SECONDS = {expected}" in source
        assert re.search(r"__[A-Z_]+__", source) is None
