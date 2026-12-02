"""Vault tools: list the user's items by name, and ask them to save one. Neither ever sees a value."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.constants.chat import SECRET_REQUEST_CARD
from app.constants.vault import LIST_VAULT_ITEMS_TOOL, REQUEST_SECRET_TOOL
from app.constants.waits import WaitCondition
from app.decorators import with_doc
from app.models.agent_models import current_stream_writer, get_user_id, read_agent_configurable
from app.models.chat_models import SourceCategory
from app.models.tool_card_registry import tool_card
from app.models.vault_db_models import VaultItemKind
from app.schemas.vault import VaultItemResponse, VaultItemTarget
from app.services.connectors.chat_notice import tell_secret_link
from app.services.vault.items import list_items
from app.services.vault.request_links import link_for, open_request
from app.services.vault.requests import preview
from app.services.wait_service import wait_for_user
from app.templates.docstrings.vault_tool_docs import ASK_TO_SAVE, LIST_VAULT_ITEMS
from shared.py.wide_events import log

_WAIT_NOTE = (
    "The task resumes by itself once they save it, so never ask them to paste it into chat, "
    "and do not retry the step that needs it this run; finish the rest and say in a few words "
    "what will happen then."
)


def _line(item: VaultItemResponse) -> str:
    where = ", ".join(item.hosts) if item.hosts else "no site"
    approved = ", ".join(grant.host for grant in item.grants) or "nowhere yet"
    totp = "; has a 2FA key" if item.has_totp else ""
    return (
        f"- {item.name} (id {item.id}): {item.kind.value} for {where}{totp}; approved: {approved}"
    )


@tool(LIST_VAULT_ITEMS_TOOL)
@with_doc(LIST_VAULT_ITEMS)
async def list_vault_items(config: RunnableConfig) -> str:
    user_id = get_user_id(config)
    log.set(tool={"name": LIST_VAULT_ITEMS_TOOL})
    items = await list_items(user_id)
    if not items:
        return "The user's vault is empty."
    return "\n".join(_line(item) for item in items)


@tool(REQUEST_SECRET_TOOL)
@with_doc(ASK_TO_SAVE)
async def request_secret(
    kind: Annotated[VaultItemKind, "login, api_key or note"],
    name: Annotated[str, "What the item is called in the vault"],
    reason: Annotated[str, "One short line: what GAIA will use it for"],
    config: RunnableConfig,
    site: Annotated[str | None, "The site a login signs in to, or an API key's only host"] = None,
    with_totp: Annotated[bool, "Also ask for the site's 2FA setup key"] = False,
) -> str:
    user_id = get_user_id(config)
    run = read_agent_configurable(config)
    log.set(tool={"name": REQUEST_SECRET_TOOL}, vault={"kind": kind})
    try:
        target = VaultItemTarget(
            item_kind=kind,
            name=name,
            hosts=[site] if site else [],
            with_totp=with_totp and kind is VaultItemKind.LOGIN,
        )
    except ValidationError as e:
        refusal: ErrorDetails = e.errors()[0]
        return f"Not asked: {refusal['msg']}"
    if kind is VaultItemKind.LOGIN and not target.hosts:
        return "Not asked: a login needs the site it signs in to."
    if run.execution_mode == "background":
        return (
            f"No user is present in a background run to save {name}. Record in your result that "
            "the user needs to add it to their vault (Settings, Vault), then carry on."
        )
    in_app = run.source_category == SourceCategory.UI.value
    request = await open_request(
        user_id, target, reason.strip(), run.conversation_id, by_link=not in_app
    )
    await wait_for_user(run, user_id, WaitCondition.SECRET_SAVED, request.id, target.name)
    if in_app:
        current_stream_writer()(tool_card(SECRET_REQUEST_CARD, await preview(request)))
        return f"A card asking the user to save {target.name} has been shown. {_WAIT_NOTE}"
    if run.conversation_id is None:
        return f"Not asked: there is no chat to send the link for {target.name} to."
    await tell_secret_link(
        run.conversation_id,
        user_id,
        f"Add {target.name} to your vault",
        f"{run.stream_id}:{request.id}",
        await link_for(request),
    )
    return (
        f"The link where they save {target.name} is being sent to the user in this chat; do "
        f"not repeat it. {_WAIT_NOTE}"
    )


tools = [list_vault_items, request_secret]
