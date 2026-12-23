"""The jobs suite judges what a run left behind, and only that."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from scripts.evals.core.providers import load_config
from scripts.evals.suites.jobs import (
    DATA_DIR,
    JobsSuite,
    ThreadCase,
    ThreadResult,
    judge,
    moment,
)
import yaml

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
            ({"draft": "kept"}, {"drafts": ["rewritten"]}, "draft"),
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
