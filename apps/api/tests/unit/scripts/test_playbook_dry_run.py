"""playbook_dry_run: each shipped recipe replayed for one user, reads only, against their next event."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterator
from datetime import UTC
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.calendar_models import GoogleCalendarEventResource
from app.scripts import playbook_dry_run as script
from app.services.system_workflows.definitions import SYSTEM_RECIPES
from app.services.workflow.playbook.dry_run import DryRun
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.runner import PlaybookRunResult
from app.services.workflow.playbook.task_hash import task_hash
from app.utils.concurrency import reset_captured_loop, run_on_captured_loop
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import (
    AnalyticsContext,
    current_analytics_context,
    worker_context,
)
from tests.helpers import last_await

MODULE = "app.scripts.playbook_dry_run"
REMINDER = "calendar:meeting_reminder"
OWNER = "owner@example.com"


def _also(task: MagicMock) -> list[MagicMock]:
    """Return the user's other calendar task, for a run over every recipe."""
    others = [key for key in sorted(SYSTEM_RECIPES) if key != task.system_key]
    return [MagicMock(id=task.id, system_key=key, title="t", body="p") for key in others]


def _patches(task: MagicMock | None, events: list[GoogleCalendarEventResource], run: AsyncMock):
    user = MagicMock(email="dana@acme.com", timezone="UTC")
    user.name = "Dana"
    repo = MagicMock()
    repo.system_tasks = AsyncMock(return_value=[] if task is None else [task, *_also(task)])
    return (
        patch(f"{MODULE}.get_user_by_id", AsyncMock(return_value=user)),
        patch(f"{MODULE}.task_repository", repo),
        patch(f"{MODULE}.get_calendar_events", AsyncMock(return_value=MagicMock(events=events))),
        patch(f"{MODULE}.run_playbook", run),
    )


@pytest.fixture(autouse=True)
def registered() -> Iterator[MagicMock]:
    """Stand in for the provider registration and forget the loop the script captures."""
    with patch("app.core.provider_registration.register_lazy_providers") as register:
        yield register
    reset_captured_loop()


@pytest.mark.unit
class TestPlaybookDryRun:
    async def test_a_sync_integration_lookup_runs_on_the_scripts_own_loop(
        self, registered: MagicMock
    ) -> None:
        """Regression: the first calendar read crashed, its database lookup bound to another loop."""
        script_loop = asyncio.get_running_loop()
        seen: list[asyncio.AbstractEventLoop] = []

        async def on_loop() -> None:
            seen.append(asyncio.get_running_loop())

        async def calendar(**_: object) -> MagicMock:
            await asyncio.to_thread(run_on_captured_loop, on_loop())
            return MagicMock(events=[GoogleCalendarEventResource(id="evt_9")])

        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        run = AsyncMock(return_value=PlaybookRunResult(ok=True, text="t"))
        first, second, _, fourth = _patches(task, [], run)

        with first, second, fourth, patch(f"{MODULE}.get_calendar_events", calendar):
            await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        assert seen == [script_loop]
        registered.assert_called_once_with()

    def test_the_replay_runs_as_system_work(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Regression: the first replayed tool call raised MissingAnalyticsContextError."""
        seen: list[AnalyticsContext] = []

        async def run(_args: argparse.Namespace) -> int:
            seen.append(current_analytics_context())
            return 0

        monkeypatch.setattr(script, "_run", run)
        monkeypatch.setattr(sys, "argv", ["playbook_dry_run", "--user-id", "u1"])

        assert script.main() == 0
        assert seen == [worker_context(Trigger.SYSTEM)]

    def test_the_command_line_names_the_user_and_at_most_one_recipe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        received: list[argparse.Namespace] = []

        async def run(args: argparse.Namespace) -> int:
            received.append(args)
            return 0

        monkeypatch.setattr(script, "_run", run)
        monkeypatch.setattr(sys, "argv", ["playbook_dry_run", "--user-id", "u1", "--key", REMINDER])

        script.main()

        assert received == [argparse.Namespace(user_id="u1", key=REMINDER)]

    @pytest.mark.parametrize(
        "argv",
        [["--key", REMINDER], ["--user-id", "u1", "--key", "calendar:unknown"]],
        ids=["no-user", "unknown-recipe"],
    )
    def test_a_bad_command_line_is_refused_before_any_run(
        self, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        run = AsyncMock()
        monkeypatch.setattr(script, "_run", run)
        monkeypatch.setattr(sys, "argv", ["playbook_dry_run", *argv])

        with pytest.raises(SystemExit) as refused:
            script.main()

        assert refused.value.code == 2
        run.assert_not_called()

    def test_help_shows_the_module_doc_and_the_recipe_option(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(sys, "argv", ["playbook_dry_run", "--help"])

        with pytest.raises(SystemExit):
            script.main()

        out = " ".join(capsys.readouterr().out.split())
        assert " ".join((script.__doc__ or "").split()) in out
        assert f"--key {{{','.join(sorted(SYSTEM_RECIPES))}}} one recipe only" in out

    async def test_the_recipe_replays_as_a_dry_run_on_the_users_next_event(self) -> None:
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        event = GoogleCalendarEventResource(id="evt_9", calendarId="dana@acme.com", summary="1:1")
        run = AsyncMock(return_value=PlaybookRunResult(ok=True, text="Heads-up."))
        first, second, third, fourth = _patches(task, [event], run)

        with first, second, third, fourth:
            failed = await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        assert failed == 0
        kwargs = last_await(run).kwargs
        assert isinstance(kwargs["dry_run"], DryRun)
        assert kwargs["fire"].instructions == "p"
        assert kwargs["fire"].trigger == {
            "trigger_data": {
                "event_id": "evt_9",
                "calendar_id": "dana@acme.com",
                "summary": "1:1",
                "start_time": None,
                "html_link": None,
            },
        }
        assert kwargs["user"] == PlaybookUser(email="dana@acme.com", name="Dana", timezone="UTC")
        assert kwargs["conversation_id"] == "dry_run_wf_1"
        assert last_await(run).args[0].created_at.tzinfo is UTC
        playbook = last_await(run).args[0]
        assert (playbook.task_id, playbook.user_id) == ("wf_1", "u1")
        assert playbook.authored_run_id is None
        assert playbook.task_hash == task_hash("t", "p")
        assert playbook.steps == SYSTEM_RECIPES[REMINDER]().steps

    async def test_a_stopped_replay_is_counted_as_failed(self) -> None:
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        event = GoogleCalendarEventResource(id="evt_9", summary="1:1")
        run = AsyncMock(return_value=PlaybookRunResult(ok=False, failure="no such event"))
        first, second, third, fourth = _patches(task, [event], run)

        with first, second, third, fourth:
            failed = await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        assert failed == 1

    async def test_a_user_without_the_workflow_is_skipped_without_a_replay(self) -> None:
        run = AsyncMock()
        first, second, third, fourth = _patches(None, [], run)

        with first, second, third, fourth:
            failed = await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        assert failed == 0
        run.assert_not_awaited()

    async def test_no_upcoming_event_stops_with_the_reason(self) -> None:
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        first, second, third, fourth = _patches(task, [], AsyncMock())

        with (
            first,
            second,
            third,
            fourth,
            pytest.raises(SystemExit) as stopped,
        ):
            await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        assert str(stopped.value) == (
            "the user has no upcoming calendar event to dry-run a calendar recipe on"
        )

    async def test_it_reads_the_users_next_events_and_prints_what_each_recipe_did(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        event = GoogleCalendarEventResource(id="evt_9", summary="1:1")
        run = AsyncMock(
            return_value=PlaybookRunResult(
                ok=True, text="Heads-up.", completed=["event (get) -> x" * 200], llm_calls=1
            )
        )
        first, second, third, fourth = _patches(task, [event], run)

        with (
            first as lookup,
            second,
            third as calendar,
            fourth,
            patch(f"{MODULE}.datetime") as clock,
        ):
            clock.now.return_value.isoformat.return_value = "2026-11-03T10:00:00+00:00"
            await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        calendar.assert_awaited_once_with(
            user_id="u1", time_min="2026-11-03T10:00:00+00:00", max_results=5
        )
        assert clock.now.call_args_list == [((UTC,),), ((UTC,),)]
        lookup.assert_awaited_once_with("u1")
        out = capsys.readouterr().out
        assert (
            f"== {REMINDER} (wf_1)\ntrigger: "
            '{"trigger_data": {"event_id": "evt_9", '
            '"calendar_id": "primary", "summary": "1:1", "start_time": null, "html_link": null}}\n'
        ) in out
        assert "  step: " + ("event (get) -> x" * 200)[:400] + "\n" in out
        assert "  model calls: 1; flagged: no\n" in out
        assert "  narration (not delivered):\nHeads-up.\n" in out

    async def test_a_flagged_run_says_why_and_a_stopped_one_says_where(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        event = GoogleCalendarEventResource(id="evt_9")
        run = AsyncMock(
            side_effect=[
                PlaybookRunResult(ok=False, failure="no such event"),
                PlaybookRunResult(ok=True, text="t", suspect="came back empty"),
            ]
        )
        first, second, third, fourth = _patches(task, [event], run)

        with first, second, third, fourth:
            failed = await script._run(argparse.Namespace(user_id="u1", key=None))

        out = capsys.readouterr().out
        assert failed == 1
        assert "  STOPPED: no such event\n" in out
        assert "flagged: came back empty\n" in out

    async def test_a_missing_workflow_skips_only_that_recipe(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        task = MagicMock(id="wf_2", system_key=sorted(SYSTEM_RECIPES)[1], title="t", body="p")
        run = AsyncMock(return_value=PlaybookRunResult(ok=True, text="t"))
        first, second, third, fourth = _patches(task, [GoogleCalendarEventResource(id="e")], run)

        with first, second, third, fourth as _, patch(f"{MODULE}.task_repository") as repo:
            repo.system_tasks = AsyncMock(return_value=[task])
            await script._run(argparse.Namespace(user_id="u1", key=None))

        repo.system_tasks.assert_awaited_once_with("u1")
        assert run.await_count == 1
        assert f"== {sorted(SYSTEM_RECIPES)[0]}: the user has no such task; skipped" in (
            capsys.readouterr().out
        )

    async def test_an_unknown_user_stops_with_the_id(self) -> None:
        with (
            patch(f"{MODULE}.get_user_by_id", AsyncMock(return_value=None)),
            pytest.raises(SystemExit, match="no user u404"),
        ):
            await script._run(argparse.Namespace(user_id="u404", key=None))

    async def test_a_user_with_no_name_or_timezone_replays_in_utc(self) -> None:
        user = MagicMock(email=OWNER, timezone=None)
        user.name = None
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        run = AsyncMock(return_value=PlaybookRunResult(ok=True, text="t"))
        first, second, third, fourth = _patches(task, [GoogleCalendarEventResource(id="e")], run)

        with (
            first,
            second,
            third,
            fourth,
            patch(f"{MODULE}.get_user_by_id", AsyncMock(return_value=user)),
        ):
            await script._run(argparse.Namespace(user_id="u1", key=REMINDER))

        assert last_await(run).kwargs["user"] == PlaybookUser(email=OWNER, name="", timezone="UTC")

    async def test_every_stopped_recipe_is_counted(self) -> None:
        task = MagicMock(id="wf_1", system_key=REMINDER, title="t", body="p")
        run = AsyncMock(return_value=PlaybookRunResult(ok=False, failure="stopped"))
        first, second, third, fourth = _patches(task, [GoogleCalendarEventResource(id="e")], run)

        with first, second, third, fourth:
            failed = await script._run(argparse.Namespace(user_id="u1", key=None))

        assert failed == len(SYSTEM_RECIPES)
