"""A connector connected from a chat platform: the key link, the sign-in link, and the code pasted back."""

from collections.abc import Coroutine, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import pytest

from app.models.connector_login import (
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginConnected,
    CliLoginFailed,
    CliLoginFailure,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
)
from app.models.conversation_log_models import Notice
from app.services.connectors import chat_connect, cli_login_state
from app.services.connectors.chat_connect import (
    take_login_reply,
)
from app.services.connectors.cli_login_state import PendingLogin, hold_pending, pending_login

USER_ID = "507f1f77bcf86cd799439011"
CONVERSATION_ID = "conv-1"
CONNECTOR_ID = "flyctl"
SESSION_ID = "session-1"
MODULE = "app.services.connectors.chat_connect"
LINK = (
    "[Sign in to Fly.io](https://fly.io/login/abc)\nYour code: ABCD-1234\n"
    "Then reply with the code it shows, or reply cancel."
)
CONNECTED = "Fly.io is connected as ann@acme.io."
SEND_ALONE = "Send the Fly.io code on its own, with nothing else in the message, or reply cancel."
_SEED = PendingLogin(connector_id=CONNECTOR_ID, name="Fly.io", session_id=SESSION_ID)


def _expires() -> datetime:
    return datetime.now(UTC) + timedelta(minutes=10)


def _waiting(*, code_error: str | None = None) -> CliLoginWaiting:
    return CliLoginWaiting(
        session_id=SESSION_ID,
        expires_at=_expires(),
        verification_url="https://fly.io/login/abc",
        user_code="ABCD-1234",
        needs_code=True,
        code_error=code_error,
    )


def _completing() -> CliLoginCompleting:
    return CliLoginCompleting(session_id=SESSION_ID, expires_at=_expires())


def _connected() -> CliLoginConnected:
    return CliLoginConnected(
        session_id=SESSION_ID, expires_at=_expires(), account_label="ann@acme.io"
    )


class _Log:
    """The conversation log: each Notice once by id, at the next seq."""

    def __init__(self) -> None:
        self.notices: dict[str, tuple[int, str]] = {}

    async def accept(
        self, ports: object, conversation_id: str, user_id: str, entry: Notice
    ) -> SimpleNamespace:
        assert (ports, conversation_id, user_id) == ("ports", CONVERSATION_ID, USER_ID)
        seq = self.notices.setdefault(entry.id, (len(self.notices) + 1, entry.text))[0]
        return SimpleNamespace(appended=SimpleNamespace(logged=SimpleNamespace(seq=seq)))

    @property
    def texts(self) -> list[str]:
        return [text for _, text in self.notices.values()]


@pytest.fixture
def log(fake_redis: fakeredis.aioredis.FakeRedis) -> Iterator[_Log]:
    conversation = _Log()
    with (
        patch("app.services.connectors.chat_notice.accept", conversation.accept),
        patch("app.services.connectors.chat_notice.runtime_ports", return_value="ports"),
        patch(f"{MODULE}._POLL_SECONDS", 0.01),
        patch(f"{MODULE}._CODE_WAIT_SECONDS", 0.5),
    ):
        yield conversation


def _states(*states: CliLoginState) -> AsyncMock:
    """Answer login_status with each state in turn, then the last one for good."""
    answers = iter([*states, *[states[-1]] * 50])

    async def status(user_id: str, connector_id: str) -> CliLoginState:
        assert (user_id, connector_id) == (USER_ID, CONNECTOR_ID)
        return next(answers)

    return AsyncMock(side_effect=status)


async def _relay(*states: CliLoginState) -> None:
    """Run the relay over states, as the task tell_cli_login spawns would."""
    with patch(f"{MODULE}.login_status", _states(*states)):
        await chat_connect._relay(USER_ID, CONVERSATION_ID, CONNECTOR_ID, "Fly.io", SESSION_ID)


async def _waiting_for_a_code(log: _Log) -> None:
    """Put a conversation where a sign-in has told its link and waits for a pasted code."""
    await _relay(_waiting(), _connected())
    log.notices.clear()
    with patch(f"{MODULE}.login_status", _states(_waiting())):
        await chat_connect._tell_state(USER_ID, CONVERSATION_ID, _waiting(), _SEED)
    assert await pending_login(CONVERSATION_ID) is not None


class TestSignInLink:
    async def test_it_starts_the_login_and_tells_the_link_the_code_and_the_connect(
        self, log: _Log
    ) -> None:
        spawned: list[Coroutine[Any, Any, Any]] = []

        def spawn(operation: str, coroutine: Coroutine[Any, Any, Any], **context: object) -> None:
            assert (operation, context) == (
                "connector_chat_login",
                {"connector": {"id": CONNECTOR_ID}},
            )
            spawned.append(coroutine)

        started = SimpleNamespace(session_id=SESSION_ID)
        relay_args: list[tuple[object, ...]] = []
        real_relay = chat_connect._relay

        def relay_spy(*args: Any) -> Coroutine[Any, Any, Any]:
            relay_args.append(args)
            return real_relay(*args)

        with (
            patch(
                f"{MODULE}.load_connector",
                AsyncMock(return_value=(SimpleNamespace(name="Fly.io"), None)),
            ) as load,
            patch(f"{MODULE}.start_login", AsyncMock(return_value=started)) as start,
            patch(f"{MODULE}.spawn_logged_task", spawn),
            patch(f"{MODULE}._relay", relay_spy),
        ):
            await chat_connect.tell_cli_login(USER_ID, CONVERSATION_ID, CONNECTOR_ID)
        load.assert_awaited_once_with(USER_ID, CONNECTOR_ID)
        start.assert_awaited_once_with(USER_ID, CONNECTOR_ID)
        [relay] = spawned
        assert relay_args == [(USER_ID, CONVERSATION_ID, CONNECTOR_ID, "Fly.io", SESSION_ID)]
        with patch(f"{MODULE}.login_status", _states(_waiting(), _connected())):
            await relay
        assert log.texts == [LINK, CONNECTED]
        link, connected = log.notices
        assert link.startswith(f"connector-login:{SESSION_ID}:link:")
        assert connected == f"connector-login:{SESSION_ID}:connected"

    async def test_a_sign_in_that_needs_no_code_does_not_ask_for_one(self, log: _Log) -> None:
        no_code = _waiting().model_copy(update={"needs_code": False, "user_code": None})
        await _relay(no_code, _connected())
        assert log.texts[0] == "[Sign in to Fly.io](https://fly.io/login/abc)"
        assert await pending_login(CONVERSATION_ID) is None


class TestCodePastedBack:
    async def test_a_message_with_no_waiting_sign_in_is_a_normal_message(self, log: _Log) -> None:
        assert await take_login_reply(CONVERSATION_ID, USER_ID, "ABCD-1234") is None
        assert log.texts == []

    async def test_a_single_word_is_the_code_and_the_connect_is_told_in_the_chat(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        statuses = _states(_waiting(), _completing(), _connected())
        with (
            patch(f"{MODULE}.login_status", statuses),
            patch(f"{MODULE}.submit_code", AsyncMock()) as submit,
        ):
            seq = await take_login_reply(CONVERSATION_ID, USER_ID, " 482913 ")
        submit.assert_awaited_once_with(USER_ID, CONNECTOR_ID, SESSION_ID, "482913")
        assert log.texts[-1] == CONNECTED
        assert seq == len(log.texts)
        assert await pending_login(CONVERSATION_ID) is None

    async def test_a_refused_code_is_told_with_why_and_the_sign_in_keeps_waiting(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        refused = _waiting(code_error="the code expired")
        with (
            patch(f"{MODULE}.login_status", _states(_waiting(), _completing(), refused)),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "000000")
        assert log.texts[-1] == (
            "That code didn't work: the code expired. Send it again, or reply cancel."
        )
        assert await pending_login(CONVERSATION_ID) is not None

    async def test_a_second_refusal_is_told_again_not_swallowed_as_a_repeat(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        refused = _waiting(code_error="the code expired")
        with patch(f"{MODULE}.submit_code", AsyncMock()):
            for code in ("111111", "222222"):
                statuses = _states(_waiting(), _completing(), refused)
                with patch(f"{MODULE}.login_status", statuses):
                    await take_login_reply(CONVERSATION_ID, USER_ID, code)
        assert sum(text.startswith("That code didn't work") for text in log.texts) == 2

    async def test_cancel_cancels_the_sign_in_and_says_so(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        cancelled = CliLoginCancelled(session_id=SESSION_ID, expires_at=_expires())
        with (
            patch(f"{MODULE}.login_status", _states(_waiting(), cancelled)),
            patch(f"{MODULE}.cancel_login", AsyncMock()) as cancel,
            patch(f"{MODULE}.submit_code", AsyncMock()) as submit,
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "Cancel")
        cancel.assert_awaited_once_with(USER_ID, CONNECTOR_ID)
        submit.assert_not_awaited()
        assert log.texts[-1] == "The Fly.io sign-in was cancelled."
        assert await pending_login(CONVERSATION_ID) is None

    async def test_a_failed_sign_in_is_told_and_takes_no_more_codes(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        failed = CliLoginFailed(
            session_id=SESSION_ID,
            expires_at=_expires(),
            error="Fly.io didn't accept the sign-in. Sign in again.",
            failure=CliLoginFailure.REFUSED,
        )
        with (
            patch(f"{MODULE}.login_status", _states(_waiting(), failed)),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "482913")
        assert log.texts[-1] == "Fly.io didn't accept the sign-in. Sign in again."
        assert list(log.notices)[-1] == f"connector-login:{SESSION_ID}:failed"
        assert await take_login_reply(CONVERSATION_ID, USER_ID, "again") is None


def _login(attempts: int = 0) -> PendingLogin:
    return PendingLogin(
        connector_id=CONNECTOR_ID, name="Fly.io", session_id=SESSION_ID, attempts=attempts
    )


class TestReplies:
    async def test_a_word_sent_while_a_code_is_checked_is_answered_not_submitted(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        with (
            patch(f"{MODULE}.login_status", _states(_completing())),
            patch(f"{MODULE}.submit_code", AsyncMock()) as submit,
        ):
            seq = await take_login_reply(CONVERSATION_ID, USER_ID, "done?")

        assert seq is not None
        submit.assert_not_awaited()
        assert log.texts[-1] == "Still checking the last Fly.io code. I'll tell you when it's done."

    async def test_asking_for_the_sign_in_again_sends_its_link_again(self, log: _Log) -> None:
        for _ in range(2):
            with patch(f"{MODULE}.login_status", _states(_waiting(), _connected())):
                await chat_connect._relay(
                    USER_ID, CONVERSATION_ID, CONNECTOR_ID, "Fly.io", SESSION_ID
                )

        assert log.texts == [LINK, CONNECTED, LINK]


class TestNoticeText:
    def test_a_timed_out_and_a_cancelled_sign_in_each_say_so_under_their_own_step(self) -> None:
        timed_out = CliLoginTimedOut(session_id=SESSION_ID, expires_at=_expires())
        cancelled = CliLoginCancelled(session_id=SESSION_ID, expires_at=_expires())
        assert chat_connect._step(timed_out, _login()) == (
            "timed_out",
            "The Fly.io sign-in timed out. Ask me to connect again.",
        )
        assert chat_connect._step(cancelled, _login()) == (
            "cancelled",
            "The Fly.io sign-in was cancelled.",
        )

    def test_a_state_with_nothing_to_tell_is_silent(self) -> None:
        assert chat_connect._step(_completing(), _login()) is None

    def test_a_refusal_with_no_reason_still_asks_for_the_code_again(self) -> None:
        refused = _waiting(code_error="").model_copy(update={"code_error": ""})
        assert chat_connect._wrong_code_text(refused) == (
            "That code didn't work. Send it again, or reply cancel."
        )

    def test_the_wait_for_a_code_marker_never_has_less_than_a_second_to_live(self) -> None:
        past = CliLoginWaiting(
            session_id=SESSION_ID,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            verification_url="https://x.example/",
        )
        assert cli_login_state._seconds_left(past) == 1


class TestPendingMarker:
    async def test_it_expires_with_the_sign_in(
        self, log: _Log, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _waiting_for_a_code(log)
        [key] = await fake_redis.keys("*:chat:*")
        assert 0 < await fake_redis.ttl(key) <= 600

    async def test_a_slow_cli_gets_a_still_checking_answer_not_silence(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        with (
            patch(f"{MODULE}._CODE_WAIT_SECONDS", 0.05),
            patch(f"{MODULE}.login_status", _states(_waiting(), _completing())),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            seq = await take_login_reply(CONVERSATION_ID, USER_ID, "482913")
        assert log.texts[-1] == "Still checking that Fly.io code. I'll tell you when it's done."
        assert seq == len(log.texts)


class TestNotTakingTheMessage:
    async def test_a_blank_message_is_never_taken(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        with patch(f"{MODULE}.submit_code", AsyncMock()) as submit:
            assert await take_login_reply(CONVERSATION_ID, USER_ID, "   ") is None
        submit.assert_not_awaited()

    async def test_a_finished_sign_in_swallows_nothing_and_drops_its_marker(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        with patch(f"{MODULE}.login_status", _states(_connected())):
            assert await take_login_reply(CONVERSATION_ID, USER_ID, "482913") is None
        assert await pending_login(CONVERSATION_ID) is None

    async def test_a_replaced_sign_in_ends_the_relay_and_drops_the_marker(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        other = _waiting().model_copy(update={"session_id": "session-2"})
        log.notices.clear()
        with patch(f"{MODULE}.login_status", _states(other)):
            await chat_connect._relay(USER_ID, CONVERSATION_ID, CONNECTOR_ID, "Fly.io", SESSION_ID)
        assert log.texts == []
        assert await pending_login(CONVERSATION_ID) is None

    async def test_an_old_refusal_is_not_told_again_before_the_cli_answers_the_new_code(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        old = _waiting(code_error="the code expired")
        with (
            patch(f"{MODULE}._CODE_WAIT_SECONDS", 0.05),
            patch(f"{MODULE}.login_status", _states(old)),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "333333")
        assert log.texts[-1].startswith("Still checking")


async def test_a_refusal_with_no_code_wait_pending_is_told_as_the_first_attempt(
    log: _Log,
) -> None:
    refused = _waiting(code_error="bad").model_copy(update={"needs_code": False})
    await chat_connect._tell_state(USER_ID, CONVERSATION_ID, refused, _SEED)
    assert list(log.notices) == [f"connector-login:{SESSION_ID}:wrong:0"]


class TestASentenceWhileACodeIsAwaited:
    async def test_it_is_held_back_with_a_send_it_alone_notice_and_never_logged(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        with (
            patch(f"{MODULE}.login_status", _states(_waiting())),
            patch(f"{MODULE}.submit_code", AsyncMock()) as submit,
        ):
            seq = await take_login_reply(CONVERSATION_ID, USER_ID, "here's the code: ABC-123")
        submit.assert_not_awaited()
        assert log.texts[-1] == SEND_ALONE
        assert seq == len(log.texts)
        assert not any("ABC-123" in text for text in log.texts)
        assert await pending_login(CONVERSATION_ID) is not None

    async def test_cancel_inside_a_sentence_is_held_not_a_cancel(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        with (
            patch(f"{MODULE}.login_status", _states(_waiting())),
            patch(f"{MODULE}.cancel_login", AsyncMock()) as cancel,
            patch(f"{MODULE}.submit_code", AsyncMock()) as submit,
        ):
            seq = await take_login_reply(CONVERSATION_ID, USER_ID, "cancel my order")
        cancel.assert_not_awaited()
        submit.assert_not_awaited()
        assert seq is not None
        assert log.texts[-1] == SEND_ALONE

    async def test_every_held_sentence_gets_its_own_answer(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        with (
            patch(f"{MODULE}.login_status", _states(_waiting())),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            first = await take_login_reply(CONVERSATION_ID, USER_ID, "two words")
            second = await take_login_reply(CONVERSATION_ID, USER_ID, "two words")
        assert first is not None
        assert second is not None
        assert first != second
        assert log.texts[-2:] == [SEND_ALONE, SEND_ALONE]

    async def test_a_sentence_after_the_sign_in_ended_is_a_normal_message(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        with patch(f"{MODULE}.login_status", _states(_connected())):
            assert await take_login_reply(CONVERSATION_ID, USER_ID, "what is this for?") is None
        assert await pending_login(CONVERSATION_ID) is None


async def test_taking_a_code_counts_the_attempt_and_keeps_the_marker_alive(
    log: _Log, fake_redis: fakeredis.aioredis.FakeRedis
) -> None:
    await _waiting_for_a_code(log)
    with (
        patch(f"{MODULE}._CODE_WAIT_SECONDS", 0.05),
        patch(f"{MODULE}.login_status", _states(_waiting())),
        patch(f"{MODULE}.submit_code", AsyncMock()),
    ):
        await take_login_reply(CONVERSATION_ID, USER_ID, "482913")
    pending = await pending_login(CONVERSATION_ID)
    assert pending is not None
    assert pending.attempts == 1
    [key] = await fake_redis.keys("*:chat:*")
    assert 0 < await fake_redis.ttl(key) <= 600


class TestWaitingOnTheCli:
    async def test_a_status_for_another_sign_in_is_not_taken_for_this_ones_answer(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        other = _connected().model_copy(update={"session_id": "session-2"})
        with (
            patch(f"{MODULE}._CODE_WAIT_SECONDS", 0.05),
            patch(f"{MODULE}.login_status", _states(_waiting(), other)),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "482913")
        assert log.texts[-1].startswith("Still checking")

    async def test_a_refusal_after_the_cli_took_the_code_is_told_even_if_it_reads_as_before(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        refused = _waiting(code_error="the code expired")
        statuses = _states(refused, _completing(), refused)
        with (
            patch(f"{MODULE}.login_status", statuses),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "444444")
        assert log.texts[-1].startswith("That code didn't work: the code expired")

    async def test_a_new_refusal_is_told_without_waiting_for_a_completing_state(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        refused = _waiting(code_error="the code expired")
        with (
            patch(f"{MODULE}.login_status", _states(_waiting(), refused)),
            patch(f"{MODULE}.submit_code", AsyncMock()),
        ):
            await take_login_reply(CONVERSATION_ID, USER_ID, "555555")
        assert log.texts[-1].startswith("That code didn't work: the code expired")

    async def test_a_reply_after_the_sign_in_was_replaced_is_a_normal_message(
        self, log: _Log
    ) -> None:
        await _waiting_for_a_code(log)
        other = _waiting().model_copy(update={"session_id": "session-2"})
        with patch(f"{MODULE}.login_status", _states(other)):
            assert await take_login_reply(CONVERSATION_ID, USER_ID, "482913") is None
        assert await pending_login(CONVERSATION_ID) is None

    async def test_a_reply_with_no_status_at_all_is_a_normal_message(self, log: _Log) -> None:
        await _waiting_for_a_code(log)
        with patch(f"{MODULE}.login_status", AsyncMock(return_value=None)):
            assert await take_login_reply(CONVERSATION_ID, USER_ID, "482913") is None
        assert await pending_login(CONVERSATION_ID) is None


class TestMarker:
    async def test_telling_a_waiting_state_again_keeps_the_attempts_already_counted(
        self, log: _Log, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        await _waiting_for_a_code(log)
        counted = _SEED.model_copy(update={"attempts": 2})
        await hold_pending(CONVERSATION_ID, counted, _waiting())
        await chat_connect._tell_state(USER_ID, CONVERSATION_ID, _waiting(), _SEED)
        pending = await pending_login(CONVERSATION_ID)
        assert pending is not None
        assert pending.attempts == 2

    async def test_a_waiting_state_with_no_code_to_take_leaves_no_marker(self, log: _Log) -> None:
        no_code = _waiting().model_copy(update={"needs_code": False})
        await chat_connect._tell_state(USER_ID, CONVERSATION_ID, no_code, _SEED)
        assert await pending_login(CONVERSATION_ID) is None


async def test_each_refused_code_is_told_by_its_own_attempt(log: _Log) -> None:
    refused = _waiting(code_error="expired")
    for attempts in (1, 2):
        held = _SEED.model_copy(update={"attempts": attempts})
        await hold_pending(CONVERSATION_ID, held, refused)
        await chat_connect._tell_state(USER_ID, CONVERSATION_ID, refused, _SEED)

    assert list(log.notices) == [
        f"connector-login:{SESSION_ID}:wrong:1",
        f"connector-login:{SESSION_ID}:wrong:2",
    ]
