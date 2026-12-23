"""/api/v1/lab/events: token-only identity, the body starts the task hearing the run."""

from collections.abc import Iterator
import json
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request
import pytest

from app.api.v1.endpoints.lab_events import LabEventResponse, report_lab_event
from app.api.v1.middleware.auth import WorkOSAuthMiddleware
from app.api.v1.middleware.entitlement_allowlist import is_free_path
from app.api.v1.routes import router as v1_router
from app.config.settings import settings
from app.constants import execute
from app.constants.execute import SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS
from app.models.execute_models import AllowedEffect
from app.services.agent_lab import lab_events, sandbox_setup
from app.services.sandbox.execute_token import ExecuteGrant, mint_execute_token
from app.services.sandbox.local_sandbox import LocalDockerSandbox
from app.utils.errors import AppError
from tests.helpers import captured_wide_event, last_await, signed_sandbox_token

# A real ObjectId: analytics refuses anything that is not a GAIA user id.
USER_ID = "507f1f77bcf86cd799439011"

MODULE = "app.api.v1.endpoints.lab_events"
SVC = "app.services.agent_lab.lab_events"
BUDGET = "app.services.sandbox.token_budget"
SECRET = "unit-test-secret-0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def _secret() -> Iterator[None]:
    with patch.object(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", SECRET):
        yield


def _bearer(user_id: str = USER_ID, run_id: str = "run-1") -> str:
    token = mint_execute_token(
        ExecuteGrant(
            effect=AllowedEffect.READ_WRITE,
            user_id=user_id,
            run_id=run_id,
            scoped_tool_names=[],
            app=None,
        ),
        ttl_seconds=60,
    )
    return f"Bearer {token}"


def _request(body: object) -> Request:
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}

    return Request({"type": "http", "method": "POST", "headers": []}, receive)


def _raw_request(payload: bytes) -> Request:
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": payload, "more_body": False}

    return Request({"type": "http", "method": "POST", "headers": []}, receive)


def _receipt(task_id: str = "628b49d96dcde97a430dd4f5", kind: str = "Stop") -> AsyncMock:
    return AsyncMock(return_value=lab_events.LabEventReceipt(task_id=task_id, kind=kind))


def _redis(*counts: int) -> MagicMock:
    client = MagicMock()
    client.incr = AsyncMock(side_effect=list(counts or (1, 1)))
    client.expire = AsyncMock()
    redis = MagicMock()
    redis.client = client
    return redis


class _Seams:
    def __init__(self, *, paid: bool, lab_on: bool) -> None:
        self.repo = MagicMock()
        self.is_paid = AsyncMock(return_value=paid)
        self.is_agent_lab_enabled = AsyncMock(return_value=lab_on)
        self.activity = AsyncMock(return_value=True)
        self.enqueue = AsyncMock()
        self.capture = MagicMock()
        self.log = MagicMock()


@pytest.mark.unit
class TestLabEventsAuth:
    async def test_missing_token_is_401_and_records_nothing(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
            patch(f"{MODULE}.log") as mocked_log,
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_request({"kind": "idle"}))
        assert err.value.status_code == 401
        record.assert_not_awaited()
        mocked_log.warning.assert_called_once_with("lab_event auth failed: bad or missing token")

    async def test_tampered_token_is_401(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_request({"kind": "idle"}), authorization=_bearer() + "x")
        assert err.value.status_code == 401
        record.assert_not_awaited()

    async def test_wrong_scheme_is_401(self) -> None:
        token = _bearer().split(" ", 1)[1]
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_request({"kind": "idle"}), authorization=f"Basic {token}")
        assert err.value.status_code == 401
        record.assert_not_awaited()


@pytest.mark.unit
class TestLabEventsIdentityFromToken:
    async def test_a_hooks_token_minted_before_the_effect_claim_still_lands(self) -> None:
        """A CLI launched before a deploy keeps its hooks token for its whole run."""
        token = signed_sandbox_token(
            {
                "user_id": USER_ID,
                "run_id": "run-1",
                "stream_id": None,
                "workflow_id": None,
                "subagent_id": None,
                "sandbox_id": None,
                "scoped_tool_names": [],
                "exp": int(time.time()) + SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS,
            }
        )
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            await report_lab_event(_request({"kind": "idle"}), authorization=f"Bearer {token}")
        assert last_await(record).args[0] == "run-1"
        assert last_await(record).kwargs["user_id"] == USER_ID

    async def test_claude_hook_with_its_own_session_id_is_accepted_for_the_token_run(
        self,
    ) -> None:
        """Claude's hook body carries Claude's session id, never GAIA's run id: the token decides."""
        body = {
            "session_id": "6f1c2b9e-4d1a-4a8e-9c2f-1b7e3d5a9c10",
            "hook_event_name": "Stop",
            "transcript_path": "/root/.claude/projects/x/6f1c.jsonl",
        }
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            await report_lab_event(_request(body), authorization=_bearer(run_id="run-1"))
        assert last_await(record).args[0] == "run-1"

    async def test_body_is_forwarded_verbatim_with_the_token_user(self) -> None:
        body = {"kind": "permission", "raw": {"nested": {"list": [1, {"deep": True}]}}}
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            response = await report_lab_event(_request(body), authorization=_bearer(user_id="u7"))
        assert last_await(record).kwargs == {"user_id": "u7", "body": body}
        assert response == LabEventResponse(ok=True, run_id="run-1")

    async def test_non_object_json_is_422(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_request(["not", "an", "object"]), authorization=_bearer())
        assert err.value == AppError(
            message="sandbox run event must be a JSON object",
            why="the body is valid JSON but not an object",
            fix="push a JSON object: the raw hook payload or {kind, raw}",
            status_code=422,
            code="agent_lab_event_not_object",
        )
        record.assert_not_awaited()

    async def test_unparseable_body_is_422(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_raw_request(b"{nope"), authorization=_bearer())
        assert err.value == AppError(
            message="sandbox run event body is not valid JSON",
            why="the push has no parseable object",
            fix="push a JSON object: the raw hook payload or {kind, raw}",
            status_code=422,
            code="agent_lab_event_not_json",
        )
        record.assert_not_awaited()


@pytest.mark.unit
class TestLabEventsBudgetAndAudit:
    async def test_exhausted_budget_is_429_and_never_records(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis(10_000, 1)),
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_request({"kind": "idle"}), authorization=_bearer())
        assert err.value.status_code == 429
        record.assert_not_awaited()

    async def test_a_long_run_is_not_cut_off_by_the_one_hour_execute_budget(
        self, fake_redis: Any
    ) -> None:
        # the receiver reused /sandbox/execute's 300-call budget, sized
        # for a 1h token, on a 13h run token; a long run with many turns hit 429
        # and gaia-hook swallowed it, so the task silently stopped hearing.
        await fake_redis.set("lab_events:calls:run-1", 300)
        with patch(f"{MODULE}.record_lab_event", _receipt()) as record:
            await report_lab_event(_request({"kind": "idle"}), authorization=_bearer())
        record.assert_awaited_once()

    async def test_per_minute_rate_limit_is_429_and_never_records(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()) as record,
            patch(f"{BUDGET}.redis_cache", _redis(5, 61)),
        ):
            with pytest.raises(AppError) as err:
                await report_lab_event(_request({"kind": "idle"}), authorization=_bearer())
        assert err.value.status_code == 429
        record.assert_not_awaited()

    async def test_every_accepted_call_is_audited_on_the_wide_event(self) -> None:
        with (
            patch(f"{MODULE}.record_lab_event", _receipt(task_id="t9", kind="Stop")),
            patch(f"{BUDGET}.redis_cache", _redis()),
        ):
            async with captured_wide_event() as event:
                await report_lab_event(
                    _request({"hook_event_name": "Stop"}), authorization=_bearer(user_id=USER_ID)
                )
        assert event["audit"] == [
            {
                "msg": "lab_event call",
                "actor": USER_ID,
                "kind": "Stop",
                "run_id": "run-1",
                "task_id": "t9",
                "ok": True,
            }
        ]
        assert event["user"] == {"id": USER_ID}
        assert event["lab_event"] == {
            "operation": "report",
            "run_id": "run-1",
            "task_id": "t9",
            "kind": "Stop",
        }

    async def test_budget_counters_are_namespaced_per_run(self) -> None:
        seen: list[str] = []

        async def _incr(key: str) -> int:
            seen.append(key)
            return 1

        redis = _redis()
        redis.client.incr = AsyncMock(side_effect=_incr)
        with (
            patch(f"{MODULE}.record_lab_event", _receipt()),
            patch(f"{BUDGET}.redis_cache", redis),
        ):
            await report_lab_event(
                _request({"kind": "idle"}), authorization=_bearer(run_id="run-7")
            )
        assert seen[0] == "lab_events:calls:run-7"
        assert seen[1].startswith("lab_events:rate:run-7:")


@pytest.mark.unit
class TestRecordLabEventWakesTheTodo:
    def test_kind_falls_back_from_plugin_kind_to_hook_name_to_generic(self) -> None:
        assert lab_events.lab_event_kind({"kind": "idle", "hook_event_name": "Stop"}) == "idle"
        assert lab_events.lab_event_kind({"hook_event_name": "Stop"}) == "Stop"
        assert lab_events.lab_event_kind({"kind": ""}) == lab_events.UNNAMED_EVENT_KIND


@pytest.mark.unit
class TestLabTokenTtl:
    def test_token_outlives_the_longest_allowed_run(self) -> None:
        """A running CLI keeps the token it launched with; re-seeding files never reaches it."""
        assert SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS > execute.SANDBOX_LAB_MAX_RUN_SECONDS

    def test_budget_window_outlives_the_token(self) -> None:
        window = execute.SANDBOX_LAB_EVENTS_BUDGET_WINDOW_SECONDS
        assert window >= SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS

    def test_hooks_mint_uses_the_run_token_ttl(self) -> None:
        with patch.object(sandbox_setup, "mint_execute_token", return_value="tok") as mint:
            sandbox_setup.mint_lab_hooks_token(USER_ID, "lab-1")
        assert mint.call_args.kwargs["ttl_seconds"] == SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS
        (grant,) = mint.call_args.args
        assert grant == ExecuteGrant(
            effect=AllowedEffect.READ_ONLY,
            user_id=USER_ID,
            run_id="lab-1",
            scoped_tool_names=[],
            app=None,
        )


@pytest.mark.unit
class TestLabSeedingFailsLoud:
    def test_unconfigured_callback_url_is_503(self) -> None:
        with patch.object(settings, "SANDBOX_LAB_EVENTS_CALLBACK_URL", ""):
            with pytest.raises(AppError) as err:
                sandbox_setup.lab_events_url(object())
        assert err.value == AppError(
            message="lab lifecycle pushes are not configured",
            why="SANDBOX_LAB_EVENTS_CALLBACK_URL is unset",
            fix="set it to the public /api/v1/lab/events URL so sandbox hooks can reach GAIA",
            status_code=503,
            code="agent_lab_events_unconfigured",
        )

    def test_a_local_sandbox_never_falls_back_to_the_public_url(self) -> None:
        # The public URL is unreachable from a local container, so its own setting must be set.
        with (
            patch.object(settings, "SANDBOX_LAB_EVENTS_CALLBACK_URL", "https://x"),
            patch.object(settings, "LOCAL_SANDBOX_LAB_EVENTS_CALLBACK_URL", None),
            pytest.raises(AppError) as err,
        ):
            sandbox_setup.lab_events_url(LocalDockerSandbox("u1"))
        assert err.value == AppError(
            message="lab lifecycle pushes are not configured",
            why="LOCAL_SANDBOX_LAB_EVENTS_CALLBACK_URL is unset",
            fix="apply docker-compose.sandbox.yml (gaia up --code-sandbox), which sets it",
            status_code=503,
            code="agent_lab_events_unconfigured",
        )

    def test_seed_without_a_run_id_is_refused(self) -> None:
        with pytest.raises(AppError) as err:
            sandbox_setup.build_seed_command("https://gaia.test/api/v1/lab/events", "tok", "")
        assert err.value == AppError(
            message="lab seed needs a run id",
            why="run_id is empty, so there is no run folder and the token names no run",
            fix="mint the run id first, then seed with it",
            status_code=500,
            code="agent_lab_seed_missing_run_id",
        )


@pytest.mark.unit
class TestLabMountAndAllowlist:
    def test_route_is_mounted_next_to_sandbox_execute(self) -> None:
        def _paths(entry: Any) -> Any:
            if hasattr(entry, "original_router"):
                for route in entry.original_router.routes:
                    yield from _paths(route)
            elif hasattr(entry, "path"):
                yield entry.path

        paths = {path for included in v1_router.routes for path in _paths(included)}
        assert "/lab/events" in paths
        assert "/sandbox/execute" in paths

    def test_auth_middleware_excludes_the_token_only_path(self) -> None:
        middleware = WorkOSAuthMiddleware(FastAPI(), workos_client=MagicMock())
        assert "/api/v1/lab/events" in middleware.exclude_paths

    def test_machine_to_machine_paths_stay_off_the_free_allowlist(self) -> None:
        assert not is_free_path("/api/v1/lab/events")
        assert not is_free_path("/api/v1/sandbox/execute")
