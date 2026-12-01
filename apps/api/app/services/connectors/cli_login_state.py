"""Where a connector's CLI sign-in is kept: the one owner of its Redis state.

The sign-in's state, the code the user typed back and the chat's wait for a pasted code all live
under CLI_LOGIN_CACHE_PREFIX, so any replica answers the card's poll, takes a code or cancels.
A sign-in whose driver died reads as timed out past its deadline.
"""

from datetime import UTC, datetime

from pydantic import BaseModel

from app.constants.connectors import CLI_LOGIN_CACHE_PREFIX, CLI_LOGIN_RESULT_TTL_SECONDS
from app.db.redis import redis_cache
from app.models.connector_login import (
    CLI_LOGIN_STATE,
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginStarting,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
    login_is_live,
)


class LoginUnavailableError(ValueError):
    """Raised when there is no sign-in to start or answer; the message is for the user."""


class PendingLogin(BaseModel):
    """The sign-in a conversation waits on a pasted code for, and how many codes it has taken."""

    connector_id: str
    name: str
    session_id: str
    attempts: int = 0


def _state_key(user_id: str, connector_id: str) -> str:
    return f"{CLI_LOGIN_CACHE_PREFIX}:{user_id}:{connector_id}"


def _code_key(session_id: str) -> str:
    return f"{CLI_LOGIN_CACHE_PREFIX}:code:{session_id}"


def _pending_key(conversation_id: str) -> str:
    return f"{CLI_LOGIN_CACHE_PREFIX}:chat:{conversation_id}"


def _seconds_left(state: CliLoginState) -> int:
    return max(int((state.expires_at - datetime.now(UTC)).total_seconds()), 1)


async def load_login(user_id: str, connector_id: str) -> CliLoginState | None:
    """Return the sign-in's state as last written, live or not."""
    raw = await redis_cache.get(_state_key(user_id, connector_id))
    return None if raw is None else CLI_LOGIN_STATE.validate_python(raw)


async def save_login(user_id: str, connector_id: str, state: CliLoginState) -> None:
    """Write a step of the sign-in, kept readable a while past its end."""
    ttl = CLI_LOGIN_RESULT_TTL_SECONDS
    if login_is_live(state):
        ttl += int((state.expires_at - datetime.now(UTC)).total_seconds())
    if not await redis_cache.set(_state_key(user_id, connector_id), state, ttl=ttl):
        raise RuntimeError("Redis refused the CLI login state")


async def login_status(user_id: str, connector_id: str) -> CliLoginState | None:
    """Return where the user's sign-in is; one still live past its deadline lost its driver."""
    state = await load_login(user_id, connector_id)
    if isinstance(state, CliLoginStarting | CliLoginWaiting | CliLoginCompleting) and not (
        login_is_live(state)
    ):
        return CliLoginTimedOut(
            session_id=state.session_id, expires_at=state.expires_at, terminal=state.terminal
        )
    return state


async def submit_code(user_id: str, connector_id: str, session_id: str, code: str) -> None:
    """Hand the driver the code the provider showed, for it to type into the CLI."""
    current = await load_login(user_id, connector_id)
    if not isinstance(current, CliLoginWaiting) or current.session_id != session_id:
        raise LoginUnavailableError("That sign-in isn't waiting for a code any more")
    if not await redis_cache.set(_code_key(session_id), code.strip(), ttl=_seconds_left(current)):
        raise RuntimeError("Redis refused the CLI login code")


async def take_code(session_id: str) -> str | None:
    """Return the code the user typed back for this sign-in, once."""
    code = await redis_cache.get_and_delete(_code_key(session_id))
    return code if isinstance(code, str) and code else None


async def cancel_login(user_id: str, connector_id: str) -> None:
    """End the user's sign-in; the driver sees it on its next poll and closes the runner."""
    current = await load_login(user_id, connector_id)
    if current is not None and login_is_live(current):
        await save_login(
            user_id,
            connector_id,
            CliLoginCancelled(
                session_id=current.session_id,
                expires_at=current.expires_at,
                terminal=current.terminal,
            ),
        )


async def pending_login(conversation_id: str) -> PendingLogin | None:
    """Return the sign-in this conversation waits on a pasted code for, if any."""
    return await redis_cache.get(_pending_key(conversation_id), PendingLogin)


async def hold_pending(conversation_id: str, pending: PendingLogin, state: CliLoginState) -> None:
    """Mark the conversation as waiting on a pasted code until the sign-in's deadline."""
    await redis_cache.set(_pending_key(conversation_id), pending, ttl=_seconds_left(state))


async def drop_pending(conversation_id: str) -> None:
    """Stop reading the conversation's replies as codes."""
    await redis_cache.delete(_pending_key(conversation_id))
