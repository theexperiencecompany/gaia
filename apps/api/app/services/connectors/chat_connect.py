"""Connect a connector from a chat platform: what the user is told and how their reply is read.

A bot user has no connect card, and a key must never be typed into chat. Every message here is a
Notice logged in the conversation, so each platform's follower delivers it as it does any other.
A key connector sends the conversation's web page, which renders the same connect card; a CLI
sign-in sends the sign-in link and relays the code the user pastes back to the login session.
"""

import asyncio
from datetime import UTC, datetime
import time

from pydantic import BaseModel
import regex

from app.constants.connectors import CLI_LOGIN_CACHE_PREFIX
from app.db.redis import redis_cache
from app.models.connector_login import (
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginConnected,
    CliLoginFailed,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
    login_is_live,
)
from app.services.connectors.chat_notice import log_notice
from app.services.connectors.cli_login import cancel_login, login_status, start_login, submit_code
from app.services.connectors.service import load_connector
from shared.py.wide_events import spawn_logged_task

# The chat copy of a connect lives in this module; a reply that cancels must be exactly this word.
CANCEL_REPLY = "cancel"
_CODE_MATCH_TIMEOUT_SECONDS = 0.1
# How often the relay reads the login, and how long a pasted code is waited on before answering.
_POLL_SECONDS = 1.0
_CODE_WAIT_SECONDS = 45.0
_PENDING_KEY_PREFIX = f"{CLI_LOGIN_CACHE_PREFIX}:chat"


class PendingLogin(BaseModel):
    """The sign-in a conversation waits on a pasted code for, and how many codes it has taken."""

    connector_id: str
    name: str
    session_id: str
    # The shape the connector's spec gives its code; None when it states none.
    code_pattern: str | None = None
    attempts: int = 0


def _pending_key(conversation_id: str) -> str:
    return f"{_PENDING_KEY_PREFIX}:{conversation_id}"


def _seconds_left(state: CliLoginState) -> int:
    return max(int((state.expires_at - datetime.now(UTC)).total_seconds()), 1)


def _waiting_text(name: str, state: CliLoginWaiting) -> str:
    lines = [f"[Sign in to {name}]({state.verification_url})"]
    if state.user_code:
        lines.append(f"Your code: {state.user_code}")
    if state.needs_code:
        lines.append(f"Then reply with the code it shows, or reply {CANCEL_REPLY}.")
    return "\n".join(lines)


def _wrong_code_text(state: CliLoginWaiting) -> str:
    why = f": {state.code_error}" if state.code_error else ""
    return f"That code didn't work{why}. Send it again, or reply {CANCEL_REPLY}."


def _step(name: str, state: CliLoginState, attempts: int) -> tuple[str, str] | None:
    """Return a sign-in state's notice as (step, text); None while it has nothing to tell."""
    match state:
        case CliLoginWaiting(code_error=None):
            return "link", _waiting_text(name, state)
        case CliLoginWaiting():
            return f"wrong:{attempts}", _wrong_code_text(state)
        case CliLoginConnected(account_label=label):
            return "connected", f"{name} is connected as {label}."
        case CliLoginFailed(error=error):
            return "failed", error
        case CliLoginTimedOut():
            return "timed_out", f"The {name} sign-in timed out. Ask me to connect again."
        case CliLoginCancelled():
            return "cancelled", f"The {name} sign-in was cancelled."
        case _:  # pragma: no mutate — falling out of the match returns the same None
            return None


async def _pending(conversation_id: str) -> PendingLogin | None:
    return await redis_cache.get(_pending_key(conversation_id), PendingLogin)


async def _tell_state(
    user_id: str,
    conversation_id: str,
    connector_id: str,
    name: str,
    state: CliLoginState,
    code_pattern: str | None = None,
) -> int | None:
    """Log what a sign-in state says, once per step, and return the notice's seq.

    The pending marker follows the state: set while a code is awaited, dropped once the sign-in ends.
    """
    pending = await _pending(conversation_id)
    if isinstance(state, CliLoginWaiting) and state.needs_code and pending is None:
        pending = PendingLogin(
            connector_id=connector_id,
            name=name,
            session_id=state.session_id,
            code_pattern=code_pattern,
        )
        await redis_cache.set(_pending_key(conversation_id), pending, ttl=_seconds_left(state))
    elif not login_is_live(state):
        await redis_cache.delete(_pending_key(conversation_id))
    step = _step(name, state, pending.attempts if pending else 0)
    if step is None:
        return None
    step_name, text = step
    return await log_notice(
        conversation_id, user_id, f"connector-login:{state.session_id}:{step_name}", text
    )


async def _relay(
    user_id: str,
    conversation_id: str,
    connector_id: str,
    name: str,
    session_id: str,
    code_pattern: str | None = None,
) -> None:
    """Tell each step of the sign-in until it ends or another sign-in replaces it."""
    while True:
        state = await login_status(user_id, connector_id)
        if state is None or state.session_id != session_id:
            await redis_cache.delete(_pending_key(conversation_id))
            return
        await _tell_state(user_id, conversation_id, connector_id, name, state, code_pattern)
        if not login_is_live(state):
            return
        await asyncio.sleep(_POLL_SECONDS)


async def tell_cli_login(user_id: str, conversation_id: str, connector_id: str) -> None:
    """Start the connector's sign-in and tell its link, and every step after, in the conversation."""
    doc, spec = await load_connector(user_id, connector_id)
    method = spec.cli_login
    entry = method.code_from_browser if method else None
    started = await start_login(user_id, connector_id)
    spawn_logged_task(
        "connector_chat_login",
        _relay(
            user_id,
            conversation_id,
            connector_id,
            doc.name,
            started.session_id,
            entry.code_pattern if entry else None,
        ),
        connector={"id": connector_id},
    )


async def _tell_outcome(
    pending: PendingLogin, user_id: str, conversation_id: str, before: CliLoginState
) -> int:
    """Tell where the sign-in got to after a code or a cancel, waiting for the CLI to answer."""
    deadline = time.monotonic() + _CODE_WAIT_SECONDS
    answered = False  # pragma: no mutate — only read as `answered or ...`
    while time.monotonic() < deadline:
        state = await login_status(user_id, pending.connector_id)
        if state is not None and state.session_id == pending.session_id:
            answered = answered or isinstance(state, CliLoginCompleting)
            refused = isinstance(state, CliLoginWaiting) and state.code_error is not None
            if not login_is_live(state) or (refused and (answered or state != before)):
                seq = await _tell_state(
                    user_id, conversation_id, pending.connector_id, pending.name, state
                )
                if seq is not None:
                    return seq
        await asyncio.sleep(
            _POLL_SECONDS / 2
        )  # pragma: no mutate — the wait's pace, not its outcome
    return await log_notice(
        conversation_id,
        user_id,
        f"connector-login:{pending.session_id}:checking:{pending.attempts}",
        f"Still checking that {pending.name} code. I'll tell you when it's done.",
    )


def _is_code(reply: str, code_pattern: str | None) -> bool:
    """Whether a reply is the code: one word, and the shape the spec gives the code when it gives one."""
    if not reply or len(reply.split()) != 1:
        return False
    if code_pattern is None:
        return True
    try:
        return regex.fullmatch(code_pattern, reply, timeout=_CODE_MATCH_TIMEOUT_SECONDS) is not None
    except TimeoutError:
        return False


async def take_login_reply(conversation_id: str, user_id: str, text: str) -> int | None:
    """Answer a message that replies to a waiting sign-in with the seq of what it told, else None.

    A reply that fits the code's shape is the code and the exact word CANCEL_REPLY cancels it;
    anything else is a normal message to the model and the sign-in stays pending. A taken reply is never logged as the user's message.
    """
    pending = await _pending(conversation_id)
    reply = text.strip()
    cancelling = reply.casefold() == CANCEL_REPLY
    if pending is None or not (cancelling or _is_code(reply, pending.code_pattern)):
        return None
    before = await login_status(user_id, pending.connector_id)
    if before is None or before.session_id != pending.session_id or not login_is_live(before):
        await redis_cache.delete(_pending_key(conversation_id))
        return None
    if cancelling:
        await cancel_login(user_id, pending.connector_id)
    else:
        pending = pending.model_copy(update={"attempts": pending.attempts + 1})
        await redis_cache.set(_pending_key(conversation_id), pending, ttl=_seconds_left(before))
        await submit_code(user_id, pending.connector_id, pending.session_id, reply)
    return await _tell_outcome(pending, user_id, conversation_id, before)
