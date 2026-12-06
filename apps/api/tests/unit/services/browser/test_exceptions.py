from __future__ import annotations

import pytest

from app.services.browser.exceptions import BrowserRecordStale

pytestmark = pytest.mark.unit


def test_a_stale_record_tells_the_model_to_take_a_fresh_snapshot_and_names_its_conversation() -> (
    None
):
    stale = BrowserRecordStale("c1")

    assert str(stale) == (
        "This browser changed or closed elsewhere since this call began (the user acted on it,"
        " or another run did). Take a fresh browser_snapshot before acting again."
    )
    assert stale.conversation_id == "c1"
