"""What the execute dispatch returns besides a tool's own output: its errors and the account a call ran as."""

from enum import StrEnum
from typing import TypedDict

from pydantic import BaseModel, ConfigDict

from app.models.agent_config import ComposioAccountSelection


class TicketData(TypedDict, total=False):
    """A ticket operation's data as the model sent it; unvalidated, hence object."""

    id: object


class ToolEffect(StrEnum):
    """What a tool may do to the user's data, GAIA's or a provider's."""

    READ = "read"
    # Creates, updates, deletes, sends, runs code, pays, connects, escalates; and
    # every tool that cannot be shown to only read.
    WRITE = "write"


class AllowedEffect(StrEnum):
    """What a caller's grant lets dispatch run: a run, a sandbox token, an OAuth grant."""

    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class Exposure(StrEnum):
    """Whose agent calls dispatch: GAIA's own, or an outside app the user connected."""

    # GAIA's agents, sandbox scripts and approval redeems: the whole registry.
    INTERNAL = "internal"
    # An outside app (Connected apps): only the tools exposed to outside apps.
    EXTERNAL = "external"


class DispatchErrorKind(StrEnum):
    UNKNOWN_TOOL = "unknown_tool"
    INVALID_ARGS = "invalid_args"
    # An internal tool reached a surface (the sandbox route) that only runs
    # integration tools — internal tools need graph runtime and stay in-graph.
    INTERNAL_TOOL = "internal_tool"
    # A registered tool outside the calling agent's tool space (a subagent
    # reaching for another integration's tools).
    OUT_OF_SCOPE = "out_of_scope"
    # A tool that can change data reached a READ_ONLY space (a read-only run,
    # token or grant).
    READ_ONLY = "read_only"
    # A tool outside apps may never call: GAIA plumbing, a tool that needs a live
    # conversation, or one that would let the app widen its own access.
    NOT_EXPOSED = "not_exposed"
    # An integration tool whose integration the user has not connected.
    NOT_CONNECTED = "not_connected"
    # `account` names no connected account of the tool's integration, or names
    # one on a tool that has no accounts to choose between.
    UNKNOWN_ACCOUNT = "unknown_account"
    # The chosen account's grant died while another account still works.
    ACCOUNT_EXPIRED = "account_expired"
    # A call that needs the user's approval reached a surface (the sandbox route)
    # with no one to ask: a connector write from a script.
    APPROVAL_REQUIRED = "approval_required"
    # The tool did not return within the host's bound. Its own outcome is
    # unknown, so this is the one failure a retry can duplicate.
    TIMEOUT = "timeout"
    # The call was sent before its run restarted and its result was lost; like a
    # timeout, its effect is unknown.
    INTERRUPTED = "interrupted"
    # An outside app sent an idempotency key it already used for a different call.
    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
    # An outside app's call that needs the user's approval: asked in GAIA, nothing ran yet.
    APPROVAL_PENDING = "approval_pending"
    # The user declined an outside app's call in GAIA.
    APPROVAL_DENIED = "approval_denied"
    # Nobody decided an outside app's call before its approval lapsed.
    APPROVAL_EXPIRED = "approval_expired"
    # The user approved an outside app's call, but GAIA could not run what they approved.
    APPROVAL_NOT_RUN = "approval_not_run"
    # A connected app's grant was revoked, went idle or lacks the write access the call needs.
    APP_DISCONNECTED = "app_disconnected"


class ConnectedApp(BaseModel):
    """An outside app calling through the user's grant: its approvals and idempotency keys are its own."""

    model_config = ConfigDict(frozen=True)

    grant_id: str
    #: The app's name as the user knows it, shown where GAIA asks them about its calls.
    name: str


class ApprovalLink(BaseModel):
    """An outside app's call waiting on the user: the approval and the GAIA page they decide it on."""

    approval_id: str
    url: str


class DispatchError(BaseModel):
    kind: DispatchErrorKind
    detail: str
    hint: str


class ExposedTool(BaseModel):
    """One tool an outside app may call, as discovery lists it."""

    name: str
    description: str
    effect: ToolEffect


class AccountChoice(BaseModel):
    """The connected account one Composio call acts as, and what analytics says about it."""

    model_config = ConfigDict(frozen=True)

    selection: ComposioAccountSelection
    display_name: str
    is_primary: bool
    account_count: int
    #: The GAIA account id a call named, so a replay targets the same account even
    #: after a rename. None is the primary account, which replay resolves again.
    account_id: str | None = None
