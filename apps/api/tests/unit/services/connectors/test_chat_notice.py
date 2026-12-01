"""The secret link a text-only chat is sent: a short page link, never a request for the secret in chat."""

from types import SimpleNamespace
from unittest.mock import patch

from app.constants.vault import SECRET_REQUEST_TTL_SECONDS
from app.models.conversation_log_models import Notice
from app.services.connectors import chat_notice

MODULE = "app.services.connectors.chat_notice"
URL = "https://gaia.example/s/abc123"


async def test_it_logs_the_requests_link_and_keeps_the_secret_off_the_chat() -> None:
    logged: list[Notice] = []

    async def accept(ports: object, conversation: str, user: str, entry: Notice) -> SimpleNamespace:
        assert (ports, conversation, user) == ("ports", "conv-1", "user-1")
        logged.append(entry)
        return SimpleNamespace(appended=SimpleNamespace(logged=SimpleNamespace(seq=1)))

    with (
        patch(f"{MODULE}.accept", accept),
        patch(f"{MODULE}.runtime_ports", return_value="ports"),
    ):
        await chat_notice.tell_secret_link("conv-1", "user-1", "Connect Resend", "ask-1", URL)

    [notice] = logged
    assert notice.id == "secret-request:ask-1"
    assert notice.origin == chat_notice.NOTICE_ORIGIN
    assert notice.text.startswith(f"[Connect Resend]({URL}) to carry on.")
    assert "never in this chat" in notice.text
    assert f"{SECRET_REQUEST_TTL_SECONDS // 60} minutes" in notice.text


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
        await chat_notice.tell_secret_link("conv-1", "user-1", "Connect Resend", "run-1", URL)
        await chat_notice.tell_secret_link("conv-1", "user-1", "Connect Resend", "run-1", URL)
        assert sends == 1
        await chat_notice.tell_secret_link("conv-1", "user-1", "Connect Resend", "run-2", URL)
        assert sends == 2
