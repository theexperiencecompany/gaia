"""Whether a playbook may do a run, and what its replay leaves on the run and on the playbook, on real Postgres.

Not exercised here: the replay itself and its place in the chat (tests/integration/real/test_task_playbooks_real.py).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.run_record import read_run_record
from app.constants.tasks import RunCause, TaskAssignee
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.conversation_log_models import TodoRun
from app.models.playbook_models import (
    PlaybookDocument,
    PlaybookRunOutcome,
    PlaybookRunStatus,
    ToolStep,
)
from app.models.task_models import TaskDocument, TaskEventDocument, TaskRunDocument
from app.models.workflow_execution_models import RecordedCall
from app.services.tasks.engine import shortcuts
from app.services.tasks.engine.shortcuts import replay, trusted_playbook
from app.services.workflow.playbook.runner import PlaybookRunResult
from app.services.workflow.playbook.task_hash import task_hash

ME = "6812f0b3c9a14e2b7d5a9e02"
TASK = "task_invoices"
TITLE = "Watch for invoices"
BODY = "Tell me of new ones."
WORDS = task_hash(TITLE, BODY)
AT = datetime(2026, 12, 1, 9, tzinfo=UTC)
READ = RecordedCall(tool_name="FETCH", result_digest='{"found": []}', replayed=True)


@pytest.fixture
async def task(make_user: MakeUser) -> TaskDocument:
    await make_user(ME)
    return await task_repository.create(
        TaskDocument(id=TASK, user_id=ME, title=TITLE, body=BODY, assignee=TaskAssignee.GAIA)
    )


@pytest.fixture
async def run(task: TaskDocument) -> TaskRunDocument:
    return await task_run_repository.create(
        TaskRunDocument(
            id="run_1",
            user_id=ME,
            task_id=TASK,
            cause=RunCause.SCHEDULE,
            status="running",
            started_at=AT,
            lease_expires_at=AT + timedelta(hours=1),
        )
    )


async def _written(words: str = WORDS) -> PlaybookDocument:
    return await playbook_repository.upsert_for_task(
        PlaybookDocument(
            task_id=TASK,
            user_id=ME,
            task_hash=words,
            description="Find the invoices",
            steps=[ToolStep(id="fetch", tool="FETCH", args={})],
            created_at=AT,
            updated_at=AT,
        )
    )


async def _kept() -> PlaybookDocument | None:
    return await playbook_repository.get_for_task(TASK, ME)


async def _noted() -> tuple[str, str | None, str | None]:
    """Return how the run is written down: by what, why, and from which playbook."""
    run = await task_run_repository.get("run_1", user_id=ME)
    assert run is not None
    reason = None if run.playbook_reason is None else run.playbook_reason.value
    return run.run_mode.value, reason, run.playbook_id


def _event(key: str) -> TaskEventDocument:
    return TaskEventDocument(
        id=key, user_id=ME, task_id=TASK, trigger_id="t", event_key=key, payload={}
    )


class TestWhichPlaybookIsTrusted:
    async def test_one_written_for_these_words_is(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        written = await _written()

        assert await trusted_playbook(task, run, [_event("a")]) == written

        stored = await task_run_repository.get(run.id, user_id=ME)
        assert stored is not None and stored.task_hash == WORDS
        assert await _noted() == ("agent", None, None)

    async def test_with_none_the_agent_does_it_and_the_runs_words_are_kept(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        assert await trusted_playbook(task, run, []) is None

        stored = await task_run_repository.get(run.id, user_id=ME)
        assert stored is not None and stored.task_hash == WORDS
        assert await _noted() == ("agent", "no_playbook", None)

    async def test_one_written_for_other_words_is_dropped(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        await _written("other words")

        with patch.object(shortcuts, "log") as log:
            assert await trusted_playbook(task, run, []) is None

        assert await _kept() is None
        assert await _noted() == ("agent", "stale_workflow_hash", None)
        log.set_ns.assert_any_call("playbook", dropped=True, dropped_because="other_words")

    @pytest.mark.parametrize("status", [PlaybookRunStatus.FAILED, PlaybookRunStatus.SUSPECT])
    async def test_a_broken_one_stays_to_be_written_again_and_does_nothing(
        self, task: TaskDocument, run: TaskRunDocument, status: PlaybookRunStatus
    ) -> None:
        written = await _written()
        await playbook_repository.record_run_outcome(TASK, ME, PlaybookRunOutcome(status, "why"))

        assert await trusted_playbook(task, run, []) is None

        assert await _kept() is not None
        assert await _noted() == ("agent", "playbook_broken", written.playbook_id)

    async def test_several_events_at_once_are_the_agents_to_read(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        await _written()

        assert await trusted_playbook(task, run, [_event("a"), _event("b")]) is None

        assert await _kept() is not None
        assert await _noted() == ("agent", "several_events", None)


class TestHowAReplayIsJudged:
    @staticmethod
    async def _replayed(
        task: TaskDocument,
        run: TaskRunDocument,
        result: PlaybookRunResult,
        playbook: PlaybookDocument | None = None,
    ) -> shortcuts.Replayed | str:
        """Judge a replay that ended this way; only the replay and the chat are stood in for."""
        playbook = playbook or await _kept() or await _written()
        with (
            patch.object(shortcuts, "_replay_in_chat", AsyncMock(return_value=result)),
            patch.object(shortcuts, "_finished", lambda *_: "delivered"),
            patch.object(shortcuts, "accept", AsyncMock()),
            patch.object(shortcuts, "runtime_ports"),
        ):
            return await replay(
                playbook, task, run, [], cast(TodoRun, SimpleNamespace(run_id=run.id)), "c1"
            )

    async def test_a_good_one_is_delivered_and_forgets_earlier_breaks(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        written = await _written()
        await playbook_repository.record_run_outcome(
            TASK, ME, PlaybookRunOutcome(PlaybookRunStatus.FAILED, "why")
        )

        done = await self._replayed(
            task, run, PlaybookRunResult(ok=True, text="Two new.", trace=[READ])
        )

        assert isinstance(done, shortcuts.Replayed) and done.trace == [READ]
        kept = await _kept()
        assert kept is not None
        assert (kept.last_run_status, kept.last_run_reason, kept.breaks) == (
            PlaybookRunStatus.SUCCESS,
            None,
            0,
        )
        assert await _noted() == ("replay", "workflow_hash_match", written.playbook_id)
        assert await read_run_record(run.id) == []

    @pytest.mark.parametrize(
        ("result", "status", "why"),
        [
            pytest.param(
                PlaybookRunResult(ok=False, failure="FETCH is down", trace=[READ]),
                PlaybookRunStatus.FAILED,
                "replay_stopped",
                id="it stopped",
            ),
            pytest.param(
                PlaybookRunResult(ok=True, suspect="FETCH found nothing", trace=[READ]),
                PlaybookRunStatus.SUSPECT,
                "replay_suspect",
                id="it is not believed",
            ),
        ],
    )
    async def test_a_bad_one_breaks_the_playbook_and_goes_to_the_agent_with_what_ran(
        self,
        task: TaskDocument,
        run: TaskRunDocument,
        result: PlaybookRunResult,
        status: PlaybookRunStatus,
        why: str,
    ) -> None:
        written = await _written()
        reason = result.failure or result.suspect

        note = await self._replayed(task, run, result)

        assert isinstance(note, str) and f"\n{reason}\n" in note
        kept = await _kept()
        assert kept is not None
        assert (kept.last_run_status, kept.last_run_reason, kept.breaks) == (status, reason, 1)
        assert await _noted() == ("replay_fallback", why, written.playbook_id)
        assert await read_run_record(run.id) == [READ]

    async def test_one_a_model_could_not_settle_costs_the_playbook_nothing(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        written = await _written()

        note = await self._replayed(
            task, run, PlaybookRunResult(ok=False, failure="nothing settles it", unsettled=True)
        )

        assert isinstance(note, str) and "nothing settles it" in note
        assert await _kept() == written
        assert await _noted() == ("replay_fallback", "replay_stopped", written.playbook_id)

    async def test_the_third_break_in_a_row_drops_it(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        bad = PlaybookRunResult(ok=False, failure="down")

        await self._replayed(task, run, bad)
        await self._replayed(task, run, bad)
        kept = await _kept()
        assert kept is not None and kept.breaks == 2
        with patch.object(shortcuts, "log") as log:
            await self._replayed(task, run, bad)

        assert await _kept() is None
        log.set_ns.assert_any_call("playbook", dropped=True, dropped_because="given_up")

    async def test_the_verdict_is_only_about_the_body_that_was_replayed(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        """One written anew while the old one ran keeps its clean record, and stays."""
        old = await _written()
        for _ in range(2):
            await playbook_repository.record_run_outcome(
                TASK, ME, PlaybookRunOutcome(PlaybookRunStatus.FAILED, "why")
            )
        new = await _written()
        assert new.revision == old.revision + 1

        await self._replayed(task, run, PlaybookRunResult(ok=False, failure="down"), old)

        kept = await _kept()
        assert kept is not None
        assert (kept.revision, kept.last_run_status) == (new.revision, PlaybookRunStatus.NOT_RUN)

    async def test_the_verdict_is_not_about_one_written_after_the_replayed_one_was_dropped(
        self, task: TaskDocument, run: TaskRunDocument
    ) -> None:
        old = await _written()
        assert await playbook_repository.delete_revision(
            TASK, ME, playbook_id=old.playbook_id, revision=old.revision
        )
        new = await _written()
        assert (new.revision, new.playbook_id == old.playbook_id) == (old.revision, False)

        await self._replayed(task, run, PlaybookRunResult(ok=False, failure="down"), old)

        kept = await _kept()
        assert kept is not None
        assert (kept.playbook_id, kept.last_run_status) == (
            new.playbook_id,
            PlaybookRunStatus.NOT_RUN,
        )
