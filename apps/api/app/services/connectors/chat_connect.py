"""Connect a connector from a chat platform: what the user is told and how their reply is read.

A bot user has no connect card, and a key must never be typed into chat. Every message here is a
Notice logged in the conversation, so each platform's follower delivers it as it does any other.
A key connector sends the conversation's web page, which renders the same connect card; a CLI
sign-in sends the sign-in link and relays the code the user pastes back to the login session.
"""

import asyncio
import uuid

from app.models.connector_login import (
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginConnected,
    CliLoginFailed,
    CliLoginStarting,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
    login_is_live,
)
from app.services.connectors.chat_notice import log_notice
from app.services.connectors.cli_login import start_login
from app.services.connectors.cli_login_state import (
    PendingLogin,
    cancel_login,
    drop_pending,
    hold_pending,
    login_status,
    pending_login,
    submit_code,
)
from app.services.connectors.service import load_connector
from shared.py.wide_events import spawn_logged_task

# The chat copy of a connect lives in this module; a reply that cancels must be exactly this word.
CANCEL_REPLY = "cancel"
# How often the relay reads the login, and how long a pasted code is waited on before answering.
_POLL_SECONDS = 1.0
_CODE_WAIT_SECONDS = 45.0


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


def _step(state: CliLoginState, login: PendingLogin) -> tuple[str, str] | None:
    """Return a sign-in state's notice as (step, text); None while it has nothing to tell."""
    name = login.name
    match state:
        case CliLoginWaiting(code_error=None):
            return f"link:{login.ask}", _waiting_text(name, state)
        case CliLoginWaiting():
            return f"wrong:{login.attempts}", _wrong_code_text(state)
        case CliLoginConnected(account_label=label):
            return "connected", f"{name} is connected as {label}."
        case CliLoginFailed(error=error):
            return "failed", error
        case CliLoginTimedOut():
            return "timed_out", f"The {name} sign-in timed out. Ask me to connect again."
        case CliLoginCancelled():
            return "cancelled", f"The {name} sign-in was cancelled."
        # pragma: no mutate start — listed so a new member fails the type check; falling through does the same
        case CliLoginStarting() | CliLoginCompleting():
            return None
        # pragma: no mutate end


async def _tell_state(
    user_id: str, conversation_id: str, state: CliLoginState, seed: PendingLogin
) -> int | None:
    """Log what a sign-in state says, once per step, and return the notice's seq.

    The pending marker follows the state: set while a code is awaited, dropped once the sign-in ends.
    """
    pending = await pending_login(conversation_id)
    if isinstance(state, CliLoginWaiting) and state.needs_code and pending is None:
        pending = seed
        await hold_pending(conversation_id, pending, state)
    elif not login_is_live(state):
        await drop_pending(conversation_id)
    attempts = pending.attempts if pending else 0
    step = _step(state, seed.model_copy(update={"attempts": attempts}))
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
) -> None:
    """Tell each step of the sign-in until it ends or another sign-in replaces it."""
    seed = PendingLogin(connector_id=connector_id, name=name, session_id=session_id)
    while True:
        state = await login_status(user_id, connector_id)
        if state is None or state.session_id != session_id:
            await drop_pending(conversation_id)
            return
        await _tell_state(user_id, conversation_id, state, seed)
        if not login_is_live(state):
            return
        await asyncio.sleep(_POLL_SECONDS)


async def tell_cli_login(user_id: str, conversation_id: str, connector_id: str) -> None:
    """Start the connector's sign-in and tell its link, and every step after, in the conversation."""
    doc, _ = await load_connector(user_id, connector_id)
    started = await start_login(user_id, connector_id)
    spawn_logged_task(
        "connector_chat_login",
        _relay(
            user_id,
            conversation_id,
            connector_id,
            doc.name,
            started.session_id,
        ),
        connector={"id": connector_id},
    )


async def _tell_outcome(
    pending: PendingLogin, user_id: str, conversation_id: str, before: CliLoginState
) -> int:
    """Tell where the sign-in got to after a code or a cancel, waiting for the CLI to answer."""
    answered = False
    try:
        async with asyncio.timeout(_CODE_WAIT_SECONDS):
            while True:
                state = await login_status(user_id, pending.connector_id)
                if state is not None and state.session_id == pending.session_id:
                    answered = answered or isinstance(state, CliLoginCompleting)
                    refused = isinstance(state, CliLoginWaiting) and state.code_error is not None
                    if not login_is_live(state) or (refused and (answered or state != before)):
                        seq = await _tell_state(user_id, conversation_id, state, pending)
                        if seq is not None:
                            return seq
                await asyncio.sleep(_POLL_SECONDS / 2)  # pragma: no mutate — pace only
    except TimeoutError:
        pass
    return await log_notice(
        conversation_id,
        user_id,
        f"connector-login:{pending.session_id}:checking:{pending.attempts}",
        f"Still checking that {pending.name} code. I'll tell you when it's done.",
    )


async def take_login_reply(conversation_id: str, user_id: str, text: str) -> int | None:
    """Answer a message that replies to a waiting sign-in with the seq of what it told, else None.

    No CLI states a fixed shape for its code (supabase 3.4.0 ensure-login.ts only requires it
    non-empty, flyctl 0.5.19 trims an opaque string), so a one-word reply is the code and the exact
    word CANCEL_REPLY cancels. A longer reply may hold the code, so it is held back and the user is
    asked to send the code alone. A taken reply is never logged as the user's message.
    """
    pending = await pending_login(conversation_id)
    words = text.split()
    if pending is None or not words:
        return None
    before = await login_status(user_id, pending.connector_id)
    if before is None or before.session_id != pending.session_id or not login_is_live(before):
        await drop_pending(conversation_id)
        return None
    if len(words) > 1:
        return await log_notice(
            conversation_id,
            user_id,
            f"connector-login:{pending.session_id}:alone:{uuid.uuid4().hex}",
            f"Send the {pending.name} code on its own, with nothing else in the message, "
            f"or reply {CANCEL_REPLY}.",
        )
    [reply] = words
    if reply.casefold() == CANCEL_REPLY:
        await cancel_login(user_id, pending.connector_id)
    elif not isinstance(before, CliLoginWaiting):
        # The CLI takes no code while it checks the last one.
        return await log_notice(
            conversation_id,
            user_id,
            f"connector-login:{pending.session_id}:busy:{uuid.uuid4().hex}",
            f"Still checking the last {pending.name} code. I'll tell you when it's done.",
        )
    else:
        pending = pending.model_copy(update={"attempts": pending.attempts + 1})
        await hold_pending(conversation_id, pending, before)
        await submit_code(user_id, pending.connector_id, pending.session_id, reply)
    return await _tell_outcome(pending, user_id, conversation_id, before)
