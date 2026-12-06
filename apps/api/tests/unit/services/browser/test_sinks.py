from unittest.mock import MagicMock

import pytest

from app.constants.browser import BROWSER_NOTICE_ORIGIN
from app.models.conversation_frame_models import ToolDataEvent
from app.models.conversation_log_models import Entry, Notice
from app.services.browser import sinks
from app.services.conversation import work_deltas
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.work_deltas import work_payloads
from shared.py.conversation_wire import ToolDataEntry

_ENTRY: ToolDataEntry = {"tool_name": "browser_task_data", "data": {"caption": "Opened the page"}}


@pytest.mark.usefixtures("fake_redis")
async def test_a_work_sink_records_the_card_under_its_conversation_and_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(work_deltas, "runtime_ports", lambda: MagicMock())
    show = sinks.work_sink("conv-1", "task-1")

    await show(_ENTRY, "words the reply already says")

    assert await work_payloads("conv-1", "task-1") == [ToolDataEvent(tool_data=_ENTRY)]
    assert await work_payloads("conv-1", "task-2") == []


async def test_a_notice_sink_logs_the_card_as_a_browser_notice_saying_the_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ports = MagicMock(spec=RuntimePorts)
    accepted: list[tuple[RuntimePorts, str, str, Entry]] = []

    async def accept(given: RuntimePorts, conversation_id: str, user_id: str, entry: Entry) -> None:
        accepted.append((given, conversation_id, user_id, entry))

    monkeypatch.setattr(sinks, "runtime_ports", lambda: ports)
    monkeypatch.setattr(sinks, "accept", accept)

    await sinks.notice_sink("conv-1", "user-1")(_ENTRY, "The browser closed.")
    await sinks.notice_sink("conv-1", "user-1")(_ENTRY, "The browser closed.")

    [(given, conversation_id, user_id, notice), (_, _, _, again)] = accepted
    assert (given, conversation_id, user_id) == (ports, "conv-1", "user-1")
    assert isinstance(notice, Notice) and isinstance(again, Notice)
    assert notice.text == "The browser closed."
    assert notice.origin == BROWSER_NOTICE_ORIGIN
    assert notice.tool_data == (_ENTRY,)
    assert notice.id.startswith(f"{BROWSER_NOTICE_ORIGIN}:")
    assert notice.id != again.id
