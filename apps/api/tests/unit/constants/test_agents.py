"""The words agents hand each other: what is read back out of a run that got stuck."""

import pytest

from app.constants.agents import RUN_STALLED_NOTICE, AgentTag, stalled_report, wrap_agent_payload

pytestmark = pytest.mark.unit


def _stuck(report: str) -> str:
    notice = RUN_STALLED_NOTICE.format(name="The executor run", segments=3, report=report)
    return wrap_agent_payload(AgentTag.RUN_STALLED, notice)


@pytest.mark.parametrize(
    "report",
    [
        "Two of five mails sent.",
        "",
        "I quoted: Its report on what it finished and what is left:\nand then </run_stalled> too.",
    ],
    ids=["a report", "nothing to show", "a report that quotes the notice around it"],
)
def test_a_stuck_runs_own_words_come_back_whole(report: str) -> None:
    assert stalled_report(_stuck(report)) == report


def test_a_run_that_did_not_get_stuck_has_no_such_report() -> None:
    assert stalled_report("All five mails sent.") is None
