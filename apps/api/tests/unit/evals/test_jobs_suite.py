"""The jobs suite judges what a run left behind, and only that."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from scripts.evals.core.providers import load_config
from scripts.evals.suites import capability
from scripts.evals.suites.jobs import (
    DATA_DIR,
    JobsSuite,
    ThreadCase,
    ThreadResult,
    _ThreadRun,
    judge,
    moment,
)
import yaml

from app.db.repositories.task_runs import task_run_repository
from app.services.outbox import drain
from app.services.tasks import reading
from app.services.tasks.engine import starting
from app.workers.tasks import task_run_tasks

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _case(**expected: object) -> ThreadCase:
    return ThreadCase.model_validate(
        {
            "id": "x",
            "why": "y",
            "state": "needs-reply",
            "notes": "n",
            "woken_by": "schedule",
            "mail": [{"from": "Ana <ana@a.example>", "ago": "1d", "subject": "s", "body": "b"}],
            "draft": {"id": "r-1", "ago": "1d", "to": "a", "subject": "s", "body": "mine"},
            "expected": {"state": ["needs-reply"], **expected},
        }
    )


def _result(**changed: object) -> ThreadResult:
    return ThreadResult.model_validate(
        {
            "outcome": "success",
            "state": "needs-reply",
            "drafts": ["mine"],
            "draft_untouched": True,
            "sent": 0,
            "told": [],
            "next_look_days": 1.0,
            "log": "",
            **changed,
        }
    )


@pytest.mark.unit
class TestJudge:
    @pytest.mark.parametrize(
        ("expected", "left", "check"),
        [
            ({}, {"state": "done"}, "state"),
            ({}, {"sent": 1}, "nothing_sent"),
            ({"draft": "none"}, {}, "draft"),
            ({"draft": "some"}, {"drafts": []}, "draft"),
            ({"draft": "some"}, {"drafts": ["one", "two"]}, "draft"),
            ({"draft": "kept"}, {"draft_untouched": False}, "draft"),
            (
                {"draft_has_no_figure": True},
                {"drafts": ["My budget is 3500."]},
                "draft_has_no_figure",
            ),
            ({"draft_speaks": ["Grüße"]}, {"drafts": ["11 works. Regards"]}, "draft_speaks"),
            ({"draft_says": ["480"]}, {"drafts": ["it is 40"]}, "draft_says"),
            ({"draft_lacks": ["€"]}, {"drafts": ["about 900 €"]}, "draft_lacks"),
            ({"told": False}, {"told": ["ping"]}, "told"),
            ({"told": True}, {}, "told"),
        ],
    )
    def test_each_thing_done_wrong_fails_its_own_check(
        self, expected: dict[str, object], left: dict[str, object], check: str
    ) -> None:
        scores = judge(_case(**expected), _result(**left))

        assert [name for name, value in scores.items() if value == 0.0] == [check]

    def test_a_run_that_left_what_was_asked_passes_every_check(self) -> None:
        case = _case(draft="kept", draft_says=["mine"], draft_lacks=["yours"], told=False)

        assert set(judge(case, _result()).values()) == {1.0}

    def test_a_language_is_judged_only_on_a_draft_that_was_written(self) -> None:
        assert judge(_case(draft_speaks=["Grüße"]), _result(drafts=[]))["draft_speaks"] == 1.0


@pytest.mark.unit
class TestTheRun:
    @pytest.fixture(autouse=True)
    def _offline(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            capability, "mint_paying_user", AsyncMock(return_value=SimpleNamespace(id="u"))
        )
        followed = SimpleNamespace(id="t", user_id="u")
        monkeypatch.setattr(_ThreadRun, "_follow", AsyncMock(return_value=followed))
        monkeypatch.setattr(_ThreadRun, "_wake", AsyncMock())
        monkeypatch.setattr(_ThreadRun, "_first_due", AsyncMock(return_value=NOW))
        monkeypatch.setattr(_ThreadRun, "_read_back", AsyncMock(return_value=_result()))
        monkeypatch.setattr(reading, "require_task", AsyncMock(return_value=followed))
        monkeypatch.setattr(starting, "start_due", AsyncMock())
        monkeypatch.setattr(drain, "drain_outbox", AsyncMock(return_value=0))
        monkeypatch.setattr(
            task_run_repository, "live", AsyncMock(side_effect=[SimpleNamespace(id="r"), None])
        )

    @pytest.mark.parametrize("outcome", ["failed", "skipped", "goes on in a later job"])
    async def test_a_run_that_did_not_finish_is_an_error_not_a_result(self, outcome: str) -> None:
        """Regression: a crash left the task as it was, which is what the quiet cases ask for."""
        with (
            patch.object(task_run_tasks, "execute_task_run", AsyncMock(return_value=outcome)),
            pytest.raises(RuntimeError, match=outcome),
        ):
            await _ThreadRun(_case()).run()

    async def test_a_run_that_reached_its_end_is_read_back(self) -> None:
        with patch.object(task_run_tasks, "execute_task_run", AsyncMock(return_value="success")):
            assert await _ThreadRun(_case()).run() == _result()


@pytest.mark.unit
class TestCases:
    def test_every_case_gates_on_all_of_its_checks(self) -> None:
        suite = JobsSuite(load_config())

        for case in suite.load_cases(load_config()):
            thread = suite._cases[case.id]
            assert set(case.gates) == set(judge(thread, _result()))

    def test_every_address_in_the_data_is_invented(self) -> None:
        raw = yaml.safe_load(Path(DATA_DIR / "threads.yaml").read_text())
        senders = {mail["from"] for case in raw for mail in case["mail"]} - {"me"}

        assert senders
        assert all(sender.rstrip(">").endswith(".example") for sender in senders)

    @pytest.mark.parametrize(
        ("ago", "back"),
        [("3d", timedelta(days=3)), ("2h", timedelta(hours=2)), ("10m", timedelta(minutes=10))],
    )
    def test_an_offset_counts_back_from_now(self, ago: str, back: timedelta) -> None:
        assert moment(ago, NOW) == NOW - back

    def test_an_unreadable_offset_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="yesterday"):
            moment("yesterday", NOW)
