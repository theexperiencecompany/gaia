"""Realistic adversarial tests for mid-chat cache stability and real-world perf paths.

Every test here reproduces a concrete latency or cache-bust bug caught in a real multi-turn
production-like chat session (connecting GitHub and Google Calendar mid-chat, clicking Approve
on a 10-event calendar batch, fetching docs/blogs, and ingesting 250 KB GitHub JSON dumps).
"""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from itertools import pairwise
import json
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from app.agents.context.assemble import assemble_context
from app.agents.context.section_context import SectionContext
from app.agents.context.tiers import AgentTier
from app.agents.core.background import executor_runner
from app.agents.core.subagents.subagent_runner import _step0_prebound_tools
from app.agents.middleware.compaction import (
    CompactionPolicy,
    ToolOutput,
    Workspace,
    compact_tool_output,
)
from app.agents.tools.integrations.calendar_tool import register_calendar_custom_tools
from app.constants.llm_ledger import LlmJob
from app.constants.summarization import COMPACTION_LLM_DIGEST_MIN_CHARS
from app.models.agent_models import AgentConfigurable
from app.models.calendar_models import (
    CalendarListResponse,
    CreateEventInput,
    DeleteEventInput,
    EventReference,
    GetEventInput,
    GoogleCalendarEventDateTime,
    GoogleCalendarEventResource,
    GoogleCalendarEventsPage,
    GoogleCalendarListEntry,
    SingleEventInput,
)
from app.models.user_models import (
    AuthenticatedUser,
    OnboardingPreferences,
    OnboardingSubdocument,
    UserDocument,
)
from app.services import calendar_service
from app.utils.concurrency import reset_captured_loop
from app.utils.webpage_fetch import (
    Crawl4aiFetcher,
    FirecrawlFetcher,
    HttpxFetcher,
    WebpageFetcher,
    _fetch_first_success,
    default_fetchers,
)
from tests._harness.context_chain import FIXED_NOW, seed_only
from tests._harness.openai_responses import Turn
from tests.e2e._harness.agent_requests import (
    ADA,
    DONE,
    agent_requests,
)
from tests.e2e._harness.graph_run import call

pytestmark = pytest.mark.e2e

_HANDOFF: dict[str, object] = call("call_executor", {"task": "check github"})["args"]


def _assert_extends(earlier: dict[str, object], later: dict[str, object]) -> None:
    """Assert later opens byte-for-byte with earlier's entire prefix (zero cache bust)."""
    assert {**later, "input": []} == {**earlier, "input": []}
    earlier_in = earlier["input"]
    later_in = later["input"]
    assert isinstance(earlier_in, list) and isinstance(later_in, list)
    assert later_in[: len(earlier_in)] == earlier_in
    assert len(later_in) > len(earlier_in)


# ---------------------------------------------------------------------------
# 1. Mid-chat OAuth integration connect NEVER busts the conversation prefix
# ---------------------------------------------------------------------------


@pytest.mark.regression
@pytest.mark.parametrize(
    ("tier", "script"),
    [
        (AgentTier.COMMS, [[("call_executor", _HANDOFF)], "Checking GitHub.", "Done.", "All set."]),
        (AgentTier.EXECUTOR, [DONE, DONE, DONE]),
    ],
    ids=["comms", "executor"],
)
async def test_connecting_new_integrations_mid_chat_extends_cache_prefix_for_all_apps(
    tier: AgentTier, script: list[Turn]
) -> None:
    """Connecting GitHub, then Google Calendar + Slack mid-chat appends a tail delta instead of rewriting message #2."""
    with_github = replace(
        ADA.knows,
        connected_integrations=[
            *ADA.knows.connected_integrations,
            {"id": "github", "name": "GitHub"},
        ],
    )
    with_cal_and_slack = replace(
        with_github,
        connected_integrations=[
            *with_github.connected_integrations,
            {"id": "googlecalendar", "name": "Google Calendar"},
            {"id": "slack", "name": "Slack"},
        ],
    )
    turn2_after_github = await seed_only(
        tier,
        user=ADA.user,
        sources=with_github,
        query="GitHub is now connected — check what shipped this month",
        now=FIXED_NOW + timedelta(minutes=3),
    )
    turn3_after_cal_slack = await seed_only(
        tier,
        user=ADA.user,
        sources=with_cal_and_slack,
        query="Calendar and Slack are connected — check clashes",
        now=FIXED_NOW + timedelta(minutes=6),
    )

    bodies = await agent_requests(
        tier,
        script,
        follow_ups=[turn2_after_github, turn3_after_cal_slack],
    )

    # Every subsequent turn must extend the prior turn byte-for-byte (0 history_rewritten).
    for earlier, later in pairwise(bodies):
        _assert_extends(earlier, later)

    final_wire = json.dumps(bodies[-1]["input"])
    assert "GitHub" in final_wire
    assert "Google Calendar" in final_wire
    assert "Slack" in final_wire


# ---------------------------------------------------------------------------
# 2. Approval / detached resume hydrates user identity, timezone, and prefs
# ---------------------------------------------------------------------------


@pytest.mark.regression
async def test_detached_approval_resume_hydrates_identity_and_preserves_dynamic_stable_cache() -> (
    None
):
    """Clicking Approve with a bare AuthenticatedUser(user_id=...) must not flip timezone to UTC or bust DYNAMIC_STABLE."""
    user_doc = UserDocument(
        id="64b7f0c2a1d3e4f5a6b7c8d9",
        email="aryan@heygaia.io",
        name="Aryan Dev",
        timezone="Asia/Calcutta",
        onboarding=OnboardingSubdocument(
            preferences=OnboardingPreferences(
                profession="Developer",
                response_style="casual and friendly",
            )
        ),
    )
    captured_items: list[executor_runner.ExecutorRunItem] = []

    async def fake_prepare_run_from_item(
        _cid: str, item: executor_runner.ExecutorRunItem
    ) -> object:
        captured_items.append(item)
        return SimpleNamespace(item=item)

    fake_log = MagicMock()
    fake_log.state = AsyncMock(return_value=SimpleNamespace(head=0))

    with (
        patch.object(executor_runner.user_repository, "get", AsyncMock(return_value=user_doc)),
        patch.object(
            executor_runner,
            "booking_of_work",
            AsyncMock(return_value=executor_runner.Booking(request_id="req-1", job=LlmJob.CHAT)),
        ),
        patch.object(
            executor_runner.conversation_repository,
            "get_source",
            AsyncMock(return_value=None),
        ),
        patch.object(
            executor_runner.conversation_repository,
            "connected_app_grant_id",
            AsyncMock(return_value=None),
        ),
        patch.object(
            executor_runner,
            "runtime_ports",
            return_value=SimpleNamespace(log=fake_log),
        ),
        patch.object(executor_runner, "turns_before", AsyncMock(return_value=[])),
        patch.object(
            executor_runner,
            "prepare_run_from_item",
            AsyncMock(side_effect=fake_prepare_run_from_item),
        ),
    ):
        await executor_runner._prepare_executor_run(
            "conv-approve-1",
            AuthenticatedUser(user_id=user_doc.id),
            "APPROVAL ap_123: create 10 calendar events",
            "task-approve-1",
            continues="task-prev-1",
        )

    assert len(captured_items) == 1
    resumed_cfg = captured_items[0]["configurable"]
    assert resumed_cfg["user_name"] == "Aryan Dev"
    assert resumed_cfg["email"] == "aryan@heygaia.io"
    assert resumed_cfg["user_timezone"] == "Asia/Calcutta"
    assert resumed_cfg["user_preferences"] is not None

    # Compare DYNAMIC_STABLE rendered from a live chat configurable vs the approval-resumed configurable.
    live_cfg: AgentConfigurable = {
        "user_id": user_doc.id,
        "email": user_doc.email,
        "user_name": user_doc.name or "",
        "user_timezone": user_doc.timezone,
        "user_preferences": resumed_cfg["user_preferences"],
        "writing_style": resumed_cfg["writing_style"],
        "thread_id": "conv-approve-1",
        "execution_mode": "interactive",
    }
    live_ctx = SectionContext.from_configurable(AgentTier.EXECUTOR, live_cfg)
    resumed_ctx = SectionContext.from_configurable(AgentTier.EXECUTOR, resumed_cfg)
    from tests._harness.context_sources import ContextSources, fake_context_sources

    with fake_context_sources(ContextSources()):
        live_assembled = await assemble_context(live_ctx)
        resumed_assembled = await assemble_context(resumed_ctx)
    assert resumed_assembled.stable.content == live_assembled.stable.content


def test_approval_resume_does_not_auto_bind_read_batch_tools() -> None:
    """Redeeming an approved write must not inflate the tool list with batch_read/run_read_script."""
    selected, _ = _step0_prebound_tools(
        "APPROVAL ap_38efc639: create 10 calendar events on primary calendar",
        None,
        {},
        opens_with=["googlecalendar", "todos"],
    )
    assert "batch_read" not in selected
    assert "run_read_script" not in selected


# ---------------------------------------------------------------------------
# 3. Multi-calendar reads & 10-event batch writes genuinely run in parallel
# ---------------------------------------------------------------------------


@pytest.mark.regression
async def test_multi_calendar_fetch_and_search_run_concurrently_with_deterministic_dedupe() -> None:
    """8 calendars must execute concurrently (a serial loop deadlocks on the barrier) and keep priority order."""
    calendars = [
        GoogleCalendarListEntry(id=f"cal_{i}", summary=f"Cal {i}", primary=(i == 0))
        for i in range(8)
    ]
    barrier = asyncio.Barrier(5)

    async def fake_fetch(
        calendar_id: str,
        user_id: str,
        page_token: str | None = None,
        time_min: str | None = None,
        time_max: str | None = None,
        max_results: int = 20,
    ) -> GoogleCalendarEventsPage:
        del user_id, page_token, time_min, time_max, max_results
        if int(calendar_id.split("_")[1]) < 5:
            await asyncio.wait_for(barrier.wait(), timeout=2.0)
        return GoogleCalendarEventsPage(
            items=[
                GoogleCalendarEventResource(
                    id=f"evt_{calendar_id}",
                    summary=f"Event on {calendar_id}",
                    start=GoogleCalendarEventDateTime(dateTime="2026-12-29T10:00:00+05:30"),
                    end=GoogleCalendarEventDateTime(dateTime="2026-12-29T11:00:00+05:30"),
                ),
                # Shared event across calendars: cal_0 must always win deduplication.
                GoogleCalendarEventResource(
                    id="shared_evt",
                    summary="Shared Standup",
                    start=GoogleCalendarEventDateTime(dateTime="2026-12-29T09:00:00+05:30"),
                    end=GoogleCalendarEventDateTime(dateTime="2026-12-29T09:30:00+05:30"),
                ),
            ]
        )

    with (
        patch.object(
            calendar_service,
            "list_calendars",
            AsyncMock(return_value=CalendarListResponse(items=calendars)),
        ),
        patch.object(
            calendar_service,
            "_resolve_selected_calendars",
            AsyncMock(return_value=calendars),
        ),
        patch.object(calendar_service, "fetch_calendar_events", AsyncMock(side_effect=fake_fetch)),
    ):
        res = await calendar_service.get_calendar_events(user_id="user-1", max_results=20)

    assert len(res.events) == 16  # 8 unique + 8 shared across calendars
    shared_tagged = [e.calendarId for e in res.events if e.id == "shared_evt" and e.calendarId]
    assert shared_tagged == ["cal_0"]


@pytest.mark.regression
def test_calendar_batch_create_delete_get_execute_10_items_in_parallel_preserving_order() -> None:
    """10-event create/delete/get batches must fan out concurrently (serial loops deadlock on the barrier)."""
    reset_captured_loop()
    captured: dict[str, Callable[..., dict[str, Any]]] = {}
    composio = MagicMock()

    def _decorator(**_kw: object):
        def _wrap(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
            captured[getattr(fn, "__name__", "")] = fn
            return fn

        return _wrap

    composio.tools.custom_tool = _decorator
    register_calendar_custom_tools(composio)

    create_barrier = threading.Barrier(5, timeout=3.0)

    def fake_write(req: object) -> dict[str, object]:
        body = getattr(req, "body", None) or {}
        summary = str(body.get("summary", ""))
        idx = int(summary.split()[-1]) if summary else 0
        if idx < 5:
            create_barrier.wait()
        return {
            "id": f"ev_{idx}",
            "summary": summary,
            "htmlLink": f"https://cal.example/{idx}",
        }

    events = [
        SingleEventInput(
            summary=f"Test Event {i}",
            start_datetime=f"2026-12-29T{10 + i:02d}:00:00+05:30",
            end_datetime=f"2026-12-29T{11 + i:02d}:00:00+05:30",
            calendar_id="primary",
        )
        for i in range(10)
    ]
    with (
        patch(
            "app.agents.tools.integrations.calendar_tool.calendar_service.get_calendar_metadata_map",
            AsyncMock(return_value=({}, {})),
        ),
        patch(
            "app.agents.tools.integrations.calendar_tool.calendar_service.announce_calendar_changed",
            AsyncMock(),
        ),
        patch(
            "app.agents.tools.integrations.calendar_tool._write_event",
            side_effect=fake_write,
        ),
        patch(
            "app.agents.tools.integrations.calendar_tool.current_stream_writer",
            return_value=MagicMock(),
        ),
    ):
        out = captured["CUSTOM_CREATE_EVENT"](
            CreateEventInput(events=events), MagicMock(), {"user_id": "user-42"}
        )

    assert out["created"] is True
    assert [e["index"] for e in out["created_events"]] == list(range(10))

    # Same concurrency proof for batch DELETE and batch GET.
    del_barrier = threading.Barrier(5, timeout=3.0)
    del_seen = 0
    del_lock = threading.Lock()

    def fake_delete(_req: object) -> dict[str, object]:
        nonlocal del_seen
        with del_lock:
            n = del_seen
            del_seen += 1
        if n < 5:
            del_barrier.wait()
        return {}

    refs = [EventReference(event_id=f"ev_{i}", calendar_id="primary") for i in range(6)]
    with (
        patch(
            "app.agents.tools.integrations.calendar_tool._write_event",
            side_effect=fake_delete,
        ),
        patch(
            "app.agents.tools.integrations.calendar_tool.calendar_service.announce_calendar_changed",
            AsyncMock(),
        ),
    ):
        del_out = captured["CUSTOM_DELETE_EVENT"](
            DeleteEventInput(events=refs), MagicMock(), {"user_id": "user-42"}
        )
    assert [r["event_id"] for r in del_out["deleted"]] == [f"ev_{i}" for i in range(6)]

    get_barrier = threading.Barrier(5, timeout=3.0)
    get_seen = 0

    def fake_get(req: object) -> dict[str, object]:
        nonlocal get_seen
        with del_lock:
            n = get_seen
            get_seen += 1
        if n < 5:
            get_barrier.wait()
        eid = str(getattr(req, "endpoint", "")).rsplit("/", 1)[-1]
        return {"id": eid, "summary": f"Title {eid}"}

    with patch(
        "app.agents.tools.integrations.calendar_tool.proxy_request_sync",
        side_effect=fake_get,
    ):
        get_out = captured["CUSTOM_GET_EVENT"](
            GetEventInput(events=refs), MagicMock(), {"user_id": "user-42"}
        )
    assert [r["event_id"] for r in get_out["events"]] == [f"ev_{i}" for i in range(6)]


# ---------------------------------------------------------------------------
# 4. Webpage fetch runs HTTP first and fails over cleanly on JS/SPA shells
# ---------------------------------------------------------------------------


@pytest.mark.regression
async def test_default_fetchers_try_fast_httpx_before_headless_chromium() -> None:
    fetchers = await default_fetchers()
    assert [type(f) for f in fetchers] == [HttpxFetcher, Crawl4aiFetcher, FirecrawlFetcher]


@respx.mock
@pytest.mark.regression
async def test_httpx_fails_over_to_browser_on_js_shell_and_succeeds_fast_on_ssr_docs() -> None:
    respx.get("https://docs.example.com/guide").mock(
        return_value=httpx.Response(
            200,
            text="<html><body><main><h1>GAIA Guide</h1><p>Real docs content here.</p></main></body></html>",
        )
    )
    respx.get("https://spa.example.com/app").mock(
        return_value=httpx.Response(
            200,
            text='<html><body><div id="__next">Loading</div><script src="/bundle.js"></script></body></html>',
        )
    )
    respx.get("https://cf.example.com/protected").mock(
        return_value=httpx.Response(
            200,
            text="<html><body><p>Just a moment... Please enable JavaScript to continue.</p></body></html>",
        )
    )

    class _FakeBrowser(WebpageFetcher):
        name = "crawl4ai"

        def __init__(self) -> None:
            self.called_urls: list[str] = []

        def is_configured(self) -> bool:
            return True

        async def fetch(self, url: str) -> str:
            self.called_urls.append(url)
            return f"# Rendered by browser: {url}"

    browser = _FakeBrowser()
    dns = {
        "docs.example.com": "93.184.216.34",
        "spa.example.com": "93.184.216.34",
        "cf.example.com": "93.184.216.34",
    }
    with patch("app.utils.url_safety._resolve", side_effect=lambda host, _port: [dns[host]]):
        # Static docs: fast HTTP wins, Chromium never touched.
        docs = await _fetch_first_success(
            "https://docs.example.com/guide", fetchers=[HttpxFetcher(), browser]
        )
        assert "GAIA Guide" in docs
        assert browser.called_urls == []

        # SPA shell & JS-required wall: Httpx rejects and Chromium fallback renders both.
        spa = await _fetch_first_success(
            "https://spa.example.com/app", fetchers=[HttpxFetcher(), browser]
        )
        cf = await _fetch_first_success(
            "https://cf.example.com/protected", fetchers=[HttpxFetcher(), browser]
        )
        assert "Rendered by browser" in spa
        assert "Rendered by browser" in cf
        assert browser.called_urls == [
            "https://spa.example.com/app",
            "https://cf.example.com/protected",
        ]


# ---------------------------------------------------------------------------
# 5. 250 KB GitHub JSON payload spills with 0ms deterministic preview (0 digest LLM calls)
# ---------------------------------------------------------------------------


@pytest.mark.regression
async def test_250kb_github_json_offload_skips_blocking_llm_digest_when_spilled() -> None:
    """Real 250 KB GitHub repos/PRs dumps must never pause 4s on an uncached digest LLM call."""
    repos = [
        {
            "id": 10_000 + i,
            "full_name": f"theexperiencecompany/repo-{i}",
            "pushed_at": "2026-12-27T12:00:00Z",
            "description": f"Production service repository #{i} " + ("detail " * 80),
            "default_branch": "main",
            "private": True,
        }
        for i in range(400)
    ]
    payload = json.dumps({"data": {"repositories": repos, "has_more_pages": False}})
    assert len(payload) > 250_000 > COMPACTION_LLM_DIGEST_MIN_CHARS

    summary_llm = MagicMock()
    summary_llm.ainvoke = AsyncMock(side_effect=AssertionError("LLM digest must not be called!"))

    with patch(
        "app.agents.middleware.compaction.write_session_file",
        AsyncMock(
            return_value=(
                "/mnt/jfs/users/u1/sessions/c1/tool_outputs/github.jsonl",
                "/workspace/sessions/c1/tool_outputs/github.jsonl",
            )
        ),
    ):
        compacted = await compact_tool_output(
            ToolOutput(
                content=payload,
                tool_name="GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER",
                tool_call_id="tc_gh_1",
            ),
            Workspace(user_id="u1", conversation_id="c1"),
            CompactionPolicy(
                max_output_chars=16_000,
                compaction_threshold=0.65,
                llm_digest_min_chars=COMPACTION_LLM_DIGEST_MIN_CHARS,
            ),
            context_usage=0.4,
            summary_llm=summary_llm,
        )

    assert compacted is not None
    summary_llm.ainvoke.assert_not_called()
    assert compacted.additional_kwargs["compaction_strategy"] == "inline_preview_workspace_spill"
    text = str(compacted.content)
    assert "of 400 records" in text
    assert "/workspace/sessions/c1/tool_outputs/github.jsonl" in text
    assert "full_name" in text


@pytest.mark.regression
async def test_280kb_github_json_skips_llm_digest_even_when_juicefs_unavailable() -> None:
    """Degraded/local runs without JuiceFS must still use 0ms deterministic preview for JSON dumps."""
    from app.services.storage.juicefs import JuiceFSUnavailable

    issues = [
        {"number": i, "title": f"PR #{i}: perf fix " + ("x" * 600), "state": "open"}
        for i in range(420)
    ]
    payload = json.dumps({"data": {"items": issues, "total_count": 420}})
    assert len(payload) > 250_000 > COMPACTION_LLM_DIGEST_MIN_CHARS

    summary_llm = MagicMock()
    summary_llm.ainvoke = AsyncMock(side_effect=AssertionError("LLM digest must not be called!"))

    with patch(
        "app.agents.middleware.compaction.write_session_file",
        AsyncMock(side_effect=JuiceFSUnavailable("local dev without juicefs")),
    ):
        compacted = await compact_tool_output(
            ToolOutput(
                content=payload,
                tool_name="GITHUB_SEARCH_ISSUES_AND_PULL_REQUESTS",
                tool_call_id="tc_gh_unspilled",
            ),
            Workspace(user_id="u1", conversation_id="c1"),
            CompactionPolicy(
                max_output_chars=16_000,
                compaction_threshold=0.65,
                llm_digest_min_chars=COMPACTION_LLM_DIGEST_MIN_CHARS,
            ),
            context_usage=0.4,
            summary_llm=summary_llm,
        )

    assert compacted is not None
    summary_llm.ainvoke.assert_not_called()
    assert compacted.additional_kwargs["compaction_strategy"] == "inline_preview_truncated"
    assert '"data.total_count": 420' in str(compacted.content)


@pytest.mark.regression
def test_proxy_client_encodes_repeated_query_params_on_endpoint_url() -> None:
    """Composio proxy collapses duplicate parameter names; repeated query keys must go on the URL."""
    from urllib.parse import parse_qsl, urlsplit

    from app.services.composio.proxy_client import ProxyRequest, proxy_request_sync

    composio = MagicMock()
    composio.tools.proxy.return_value = MagicMock(status=200, data={"ok": True}, headers={})
    with (
        patch("app.services.composio.proxy_client._get_composio", return_value=composio),
        patch(
            "app.services.composio.proxy_client.scoped_connected_account_id",
            return_value="ca_gmail_1",
        ),
    ):
        proxy_request_sync(
            ProxyRequest(
                user_id="u1",
                toolkit="GMAIL",
                endpoint="https://gmail.googleapis.com/gmail/v1/users/me/messages/m1",
                method="GET",
                query={
                    "format": "metadata",
                    "metadataHeaders": ["From", "To", "Subject", "Date"],
                    "fields": "id,payload/headers",
                },
            )
        )

    kwargs = composio.tools.proxy.call_args.kwargs
    url_pairs = parse_qsl(urlsplit(kwargs["endpoint"]).query)
    assert url_pairs == [
        ("metadataHeaders", "From"),
        ("metadataHeaders", "To"),
        ("metadataHeaders", "Subject"),
        ("metadataHeaders", "Date"),
    ]
    param_names = [p["name"] for p in kwargs["parameters"]]
    assert "metadataHeaders" not in param_names
    assert set(param_names) == {"format", "fields"}
