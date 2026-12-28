"""Where a connector's CLI sign-in is, as the card polls it and the driver records it.

starting -> waiting (the link and code to approve, or a code to type back) -> completing ->
connected; any of them may end failed, timed_out or cancelled instead.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from pydantic.alias_generators import to_camel

from app.models.connector_terminal import ConnectorTerminal


class CliLoginPhase(StrEnum):
    STARTING = "starting"
    WAITING = "waiting"
    COMPLETING = "completing"
    CONNECTED = "connected"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


class CliLoginFailure(StrEnum):
    """Why a sign-in failed: the CLI quit, GAIA couldn't run or keep it, or the provider refused it."""

    EXITED = "exited"
    INSTALL = "install"
    RUNNER = "runner"
    LIMIT = "limit"
    CAPTURE_LIMIT = "capture_limit"
    NOTHING_CAPTURED = "nothing_captured"
    REFUSED = "refused"
    CRASHED = "crashed"
    # The process running it stopped: a deploy, a restart or a kill.
    INTERRUPTED = "interrupted"


_LIVE_PHASES = frozenset({CliLoginPhase.STARTING, CliLoginPhase.WAITING, CliLoginPhase.COMPLETING})


class _CliLoginState(BaseModel):
    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)

    session_id: str
    # When GAIA gives up on the sign-in; a live phase read past it has lost its driver.
    expires_at: datetime
    # The CLI's command and scrubbed output so far, for the terminal view; None before it starts.
    terminal: ConnectorTerminal | None = None


class CliLoginStarting(_CliLoginState):
    """GAIA is installing the CLI and starting its login."""

    phase: Literal[CliLoginPhase.STARTING] = CliLoginPhase.STARTING


class CliLoginWaiting(_CliLoginState):
    """The CLI printed where to approve the sign-in; the user is doing it."""

    phase: Literal[CliLoginPhase.WAITING] = CliLoginPhase.WAITING
    verification_url: str
    user_code: str | None = None
    # The CLI needs a code the provider shows after approval; the card asks the user for it.
    needs_code: bool = False
    # Why the last code the user typed back was not accepted.
    code_error: str | None = None


class CliLoginCompleting(_CliLoginState):
    """The CLI finished; GAIA is keeping its sign-in and checking it works."""

    phase: Literal[CliLoginPhase.COMPLETING] = CliLoginPhase.COMPLETING


class CliLoginConnected(_CliLoginState):
    phase: Literal[CliLoginPhase.CONNECTED] = CliLoginPhase.CONNECTED
    account_label: str


class CliLoginFailed(_CliLoginState):
    phase: Literal[CliLoginPhase.FAILED] = CliLoginPhase.FAILED
    error: str
    failure: CliLoginFailure


class CliLoginTimedOut(_CliLoginState):
    phase: Literal[CliLoginPhase.TIMED_OUT] = CliLoginPhase.TIMED_OUT


class CliLoginCancelled(_CliLoginState):
    phase: Literal[CliLoginPhase.CANCELLED] = CliLoginPhase.CANCELLED


CliLoginState = Annotated[
    CliLoginStarting
    | CliLoginWaiting
    | CliLoginCompleting
    | CliLoginConnected
    | CliLoginFailed
    | CliLoginTimedOut
    | CliLoginCancelled,
    Field(discriminator="phase"),
]
CLI_LOGIN_STATE: TypeAdapter[CliLoginState] = TypeAdapter(CliLoginState)
# Where a sign-in can end.
CliLoginEnded = CliLoginConnected | CliLoginFailed | CliLoginTimedOut | CliLoginCancelled


def login_is_live(state: CliLoginState) -> bool:
    """Say whether a sign-in is still under way: a live phase, before its deadline."""
    return state.phase in _LIVE_PHASES and datetime.now(UTC) < state.expires_at


class CliLoginCodeRequest(BaseModel):
    """The code the provider showed after approval, for GAIA to type into the waiting CLI."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)

    session_id: str
    code: str = Field(min_length=1, max_length=512)
