"""The agent's instruction for a connect ask, per client: a UI card, a chat app, a background run.

UI clients render a connect card, so the text points at it; bots need a link inline. A
background run has no user present, so it is told to record the gap and carry on.
"""

from enum import StrEnum
from typing import NamedTuple

from app.constants.integrations import ACCOUNT_NEEDS_RECONNECT_HINT, ConnectMode
from app.models.connector_models import ConnectorSpec
from app.models.integration_models import IntegrationAccount
from app.schemas.vault import McpTokenTarget
from app.services.connect_link_service import build_connect_link_url
from app.services.connectors.connect_offer import send_connect_link
from app.services.integrations.standalone_auth import StandaloneAuth
from app.services.vault.request_links import send_connect_secret_link


class Ask(NamedTuple):
    """What the user is asked to do, as the card says it and as the agent is told."""

    card: str
    lead: str
    verb: str
    gap: str
    button: str


class Renewal(StrEnum):
    """How the user renews a dead connection: the integration's auth methods decide."""

    SIGN_IN = "sign_in"
    KEY = "key"
    SIGN_IN_OR_KEY = "sign_in_or_key"


def renewal_for(connector: ConnectorSpec | None) -> Renewal:
    """Renew a connector the way it connects; every other integration signs in again."""
    if connector is None or connector.key is None:
        return Renewal.SIGN_IN
    return Renewal.KEY if connector.cli_login is None else Renewal.SIGN_IN_OR_KEY


def _expired_ask(name: str, renewal: Renewal) -> Ask:
    match renewal:
        case Renewal.KEY:
            return Ask(
                card=f"Your {name} key stopped working. Paste a new key to keep using it.",
                lead=f"The user's {name} key stopped working: the provider refuses it, so "
                f"they must paste a new key. Do NOT tell them to sign in, or to connect {name} "
                "for the first time.",
                verb="paste a new key for",
                gap=f"the {name} key stopped working",
                button="card to paste a new key",
            )
        case Renewal.SIGN_IN_OR_KEY:
            action = "Sign in again or paste a new key"
            how = "sign in again or paste a new key"
        case Renewal.SIGN_IN:
            action, how = "Sign in again", "sign in again"
    return Ask(
        card=f"Your {name} connection expired. {action} to keep using it.",
        lead=f"The user's {name} connection EXPIRED. They had it connected and the "
        f"access has since died, so they must {how}. Do NOT tell them to connect "
        f"{name} for the first time.",
        verb="reconnect",
        gap=f"the {name} connection expired",
        button="reconnect button",
    )


def ask_for(
    mode: ConnectMode, expired: bool, name: str, account: str | None, renewal: Renewal
) -> Ask:
    """Word the ask for mode: a lost account, another account, a refresh, an expiry or a first connect."""
    if account is not None:
        return Ask(
            card=f"Your {name} account {account} lost its connection. Sign in as {account} "
            "again to keep using it.",
            lead=f"The user's {name} account {account} lost its connection and must be signed "
            f"in again. {ACCOUNT_NEEDS_RECONNECT_HINT}",
            verb="reconnect",
            gap=f"the {name} account {account} lost its connection",
            button="reconnect button",
        )
    if mode is ConnectMode.ADD_ACCOUNT:
        return Ask(
            card=f"Add another {name} account. Sign in with the account you want to add.",
            lead=f"The user wants to add another {name} account; their current accounts stay "
            "connected.",
            verb="add another account to",
            gap=f"another {name} account was not added",
            button="button to add the account",
        )
    if mode is ConnectMode.RECONNECT and not expired:
        return Ask(
            card=f"Your {name} connection needs fresh authorization. Reauthorize to keep using it.",
            lead=f"The user's {name} connection needs fresh authorization; they need to "
            "reconnect to refresh access.",
            verb="reconnect",
            gap=f"the {name} connection needs a refresh",
            button="reconnect button",
        )
    if expired:
        return _expired_ask(name, renewal)
    return Ask(
        card=f"To use {name} features, please connect your account first.",
        lead=f"{name} needs to be connected.",
        verb="connect",
        gap=f"{name} is not connected",
        button="connect button",
    )


class ConnectPrompt(NamedTuple):
    """The facts every channel-specific instruction needs."""

    ask: Ask
    integration_id: str
    integration_name: str
    user_id: str
    account: IntegrationAccount | None
    auth: StandaloneAuth
    integrations_url: str
    conversation_id: str | None
    # Names this run's ask, so a replayed tool call tells the user once.
    ask_id: str


def background_message(prompt: ConnectPrompt) -> str:
    """Record the gap and carry on: a background run has nobody to act."""
    ask = prompt.ask
    if prompt.auth.kind == "token_only":
        return (
            f"{ask.lead} This integration authenticates with an API key, so no standalone "
            "authorization URL exists. This is a background run and no user is present to "
            f"enter it, so retrying {prompt.integration_name} this run cannot succeed. Record in "
            f"your result that {ask.gap} and that the user must enter the API key at "
            f"{prompt.integrations_url}, then carry on with the rest of the task."
        )
    if prompt.auth.kind in ("unavailable", "connector"):
        return (
            f"{ask.lead} No standalone authorization URL is available for this integration. "
            "This is a background run and no user is present, so retrying "
            f"{prompt.integration_name} this run cannot succeed. Record in your result that "
            f"{ask.gap} (the user can {ask.verb} it at {prompt.integrations_url}), then carry on "
            "with the rest of the task."
        )
    return (
        f"{ask.lead} This is a background run and no user is present to {ask.verb} it, so "
        f"retrying {prompt.integration_name} this run cannot succeed. Record in your result that "
        f"{ask.gap} (the user can {ask.verb} it at {prompt.integrations_url}), then carry on with "
        "the rest of the task."
    )


# The card asks on its own; words asking again go stale the moment the user acts on it.
_NO_ASK = "never ask them to connect, paste or click anything, and never mention the card."


def _stop_note(integration_name: str) -> str:
    """Tell the agent to end the integration's part of the run: the user's action starts a new turn."""
    return (
        f"Nothing more can be done with {integration_name} until they do, so do not "
        f"call any {integration_name} tool again this run. The work picks up by itself "
        "once they do, so finish the rest of the task and say in a few words what will happen "
        "then."
    )


def ui_message(prompt: ConnectPrompt) -> str:
    """Point at the card a UI client renders, relaying any standalone URL, and end the integration's part of the run."""
    ask = prompt.ask
    stop = _stop_note(prompt.integration_name)
    if prompt.auth.kind == "oauth" and prompt.auth.url:
        return (
            f"{ask.lead} A {ask.button} has been shown to the user, and a standalone "
            f"authorization URL is available: {prompt.auth.url}. Relay that URL verbatim as a "
            f"clickable link so the user can {ask.verb} even if the card is not visible. {stop}"
        )
    if prompt.auth.kind == "token_only":
        return (
            f"{ask.lead} This integration authenticates with an API key, so no standalone "
            f"authorization URL exists. A {ask.button} has been shown to the user, and the card "
            f"asks for the key itself, so {_NO_ASK} {stop}"
        )
    if prompt.auth.kind == "connector":
        return (
            f"{ask.lead} A {ask.button} has been shown to the user. The card "
            f"{prompt.auth.card_offer}, so {_NO_ASK} {stop}"
        )
    if prompt.auth.kind == "unavailable":
        return (
            f"{ask.lead} A {ask.button} has been shown to the user, but no standalone "
            f"authorization URL is available right now. The card asks them itself, so {_NO_ASK} "
            f"{stop}"
        )
    return (
        f"{ask.lead} A {ask.button} has been shown to the user, so do NOT include any URL in "
        f"your reply, the UI card handles it. The card asks them itself, so {_NO_ASK} {stop}"
    )


async def text_only_message(prompt: ConnectPrompt) -> str:
    """Inline what a bot user needs: the login-free connect link or the integrations page."""
    ask = prompt.ask
    if prompt.auth.kind == "token_only" and prompt.conversation_id is not None:
        await send_connect_secret_link(
            McpTokenTarget(integration_id=prompt.integration_id),
            user_id=prompt.user_id,
            conversation_id=prompt.conversation_id,
            integration_name=prompt.integration_name,
            ask_id=prompt.ask_id,
        )
        return (
            f"{ask.lead} The link where they add the API token is being sent to the user in "
            f"this chat, so {_NO_ASK} Do not repeat the link. {_stop_note(prompt.integration_name)}"
        )
    if prompt.auth.kind == "token_only" and prompt.conversation_id is not None:
        await send_connect_secret_link(
            McpTokenTarget(integration_id=prompt.integration_id),
            user_id=prompt.user_id,
            conversation_id=prompt.conversation_id,
            integration_name=prompt.integration_name,
            ask_id=prompt.ask_id,
        )
        return (
            f"{ask.lead} The link where they add the API token is being sent to the user in "
            f"this chat, so {_NO_ASK} Do not repeat the link. {_stop_note(prompt.integration_name)}"
        )
    if prompt.auth.kind == "token_only":
        return (
            f"{ask.lead} This integration authenticates with an API key, so no standalone "
            "authorization URL exists. The user is on a text-only platform (no UI); ask them "
            f"to open {prompt.integrations_url} and enter the API key to connect "
            f"{prompt.integration_name} there."
        )
    if prompt.auth.kind == "connector":
        if prompt.auth.connector is not None and prompt.conversation_id is not None:
            sent = await send_connect_link(
                prompt.auth.connector,
                user_id=prompt.user_id,
                conversation_id=prompt.conversation_id,
                integration_id=prompt.integration_id,
                integration_name=prompt.integration_name,
                ask_id=prompt.ask_id,
            )
            return (
                f"{ask.lead} The {sent} is being sent to the user in this chat, so "
                f"{_NO_ASK} Do not repeat the link. {_stop_note(prompt.integration_name)}"
            )
        return (
            f"{ask.lead} No standalone authorization URL is available for this integration. "
            f"The user is on a text-only platform (no UI); ask them to open "
            f"{prompt.integrations_url} and {ask.verb} {prompt.integration_name} there."
        )
    connect_url = await build_connect_link_url(
        prompt.user_id, prompt.integration_id, prompt.account.id if prompt.account else None
    )
    if not connect_url:
        return (
            f"{ask.lead} The user is on a text-only platform (no UI). Ask them to open "
            f"{prompt.integrations_url} and {ask.verb} {prompt.integration_name} there."
        )
    return (
        f"{ask.lead} The user is on a text-only platform (no UI). "
        f"Include this URL verbatim in your result so the comms agent can relay it to the user, "
        f"and tell them it is valid for 1 hour: {connect_url}"
    )
