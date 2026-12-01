"""The key connector's link: the conversation's web page, never a request for the key in chat."""

from types import SimpleNamespace
from unittest.mock import patch

from app.models.conversation_log_models import Notice
from app.services.connectors import chat_notice

MODULE = "app.services.connectors.chat_notice"


async def test_it_logs_the_conversations_web_page_from_the_configured_web_app_and_keeps_the_key_off_the_chat() -> (
    None
):
    logged: list[Notice] = []

    async def accept(ports: object, conversation: str, user: str, entry: Notice) -> SimpleNamespace:
        assert (ports, conversation, user) == ("ports", "conv-1", "user-1")
        logged.append(entry)
        return SimpleNamespace(appended=SimpleNamespace(logged=SimpleNamespace(seq=1)))

    links = SimpleNamespace(
        conversation_page=lambda conversation: f"https://web.example/c/{conversation}"
    )
    with (
        patch(f"{MODULE}.accept", accept),
        patch(f"{MODULE}.runtime_ports", return_value="ports"),
        patch(f"{MODULE}.FILE_LINKS", links),
    ):
        await chat_notice.tell_key_connect("conv-1", "user-1", "Resend", "ask-1")
    [notice] = logged
    assert notice.text.startswith("[Connect Resend](https://web.example/c/conv-1)")
    assert "not in this chat" in notice.text


async def test_a_replayed_ask_tells_the_user_once_and_a_new_ask_tells_again() -> None:
    ids: set[str] = set()
    sends = 0

    async def accept(
        _ports: object, _conversation: str, _user: str, entry: Notice
    ) -> SimpleNamespace:
        nonlocal sends
        if entry.id not in ids:
            ids.add(entry.id)
            sends += 1
        return SimpleNamespace(appended=SimpleNamespace(logged=SimpleNamespace(seq=sends)))

    with (
        patch(f"{MODULE}.accept", accept),
        patch(f"{MODULE}.runtime_ports", return_value=None),
    ):
        await chat_notice.tell_key_connect("conv-1", "user-1", "Resend", "run-1:resend")
        await chat_notice.tell_key_connect("conv-1", "user-1", "Resend", "run-1:resend")
        assert sends == 1
        await chat_notice.tell_key_connect("conv-1", "user-1", "Resend", "run-2:resend")
        assert sends == 2
