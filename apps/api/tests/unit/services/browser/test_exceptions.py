from __future__ import annotations

import pytest

from app.browser_host.wire import ConflictReason
from app.constants.browser import BROWSER_RECORD_STALE
from app.services.browser.exceptions import BrowserHostConflict, BrowserRecordStale

pytestmark = pytest.mark.unit


def test_a_stale_record_names_its_conversation() -> None:
    stale = BrowserRecordStale("c1")

    assert stale.conversation_id == "c1"


def test_a_stale_record_tells_the_executor_to_read_the_page_again() -> None:
    assert str(BrowserRecordStale("c1")) == BROWSER_RECORD_STALE


@pytest.mark.parametrize("reason", list(ConflictReason))
def test_a_host_conflict_reads_as_the_reason_the_host_gave(reason: ConflictReason) -> None:
    conflict = BrowserHostConflict(reason)

    assert (str(conflict), conflict.reason) == (reason.value, reason)
