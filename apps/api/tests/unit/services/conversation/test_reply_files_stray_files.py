"""Regression for Dec 8: a run that edited two files delivered both, stray .txt included."""

import pytest

from app.constants.chat import ARTIFACT_CARD
from app.services.conversation.reply_files import reply_files
from shared.py.conversation_wire import ToolDataEntry


def _artifact(path: str) -> ToolDataEntry:
    return {"tool_name": ARTIFACT_CARD, "data": {"event": "upsert", "path": path}}


@pytest.mark.regression
def test_a_reply_naming_one_of_two_changed_files_sends_only_that_one() -> None:
    cards: list[ToolDataEntry] = [_artifact("notes.txt"), _artifact("report.pdf")]

    files = reply_files(cards, "The summary is in report.pdf.", "c1", "https://app.test/c/c1")

    assert [f.path for f in files] == ["report.pdf"]
