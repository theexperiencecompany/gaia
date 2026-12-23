"""check_access: whether GAIA can act as the user on an app or a site right now, before a run tries."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool

from app.config.oauth_config import get_integration_by_id, get_short_name_mapping
from app.constants.integrations import IntegrationStatus
from app.constants.task_work import CHECK_ACCESS_TOOL
from app.models.agent_models import get_user_id
from app.services.browser.storage_persistence import login_saved_on_for_loading
from app.services.integrations.user_integrations import get_user_integration_records
from app.utils.sites import site_of


@tool(CHECK_ACCESS_TOOL)
async def check_access(
    config: RunnableConfig,
    site_or_integration: Annotated[
        str,
        "A connected app by its id or short name (gmail, googlecalendar, notion) or a website "
        "by its address (cloud.google.com).",
    ],
) -> str:
    """Say whether GAIA is signed in to an app or a website for the user, without opening anything.

    Call it before work that needs a sign-in. An app answers from its connection, a website
    from the login the user saved in GAIA's browser.
    """
    user_id = get_user_id(config)
    target = site_or_integration.strip()
    integration_id = get_short_name_mapping().get(target.lower(), target.lower())
    known = get_integration_by_id(integration_id)
    # A custom MCP app lives only in the user's own records, never in the catalog.
    record = next(
        (
            r
            for r in await get_user_integration_records(user_id)
            if r.integration_id in {target, integration_id}
        ),
        None,
    )
    if record is not None or known is not None:
        name = known.name if known is not None else target
        if record is None:
            return f"Cannot use {name}: it is not connected."
        if record.status is IntegrationStatus.CONNECTED:
            return f"{name} is connected: its tools can be used."
        return f"Cannot use {name}: it is {record.status.value}, so the user has to sign in again."
    site = site_of(target)
    if site is None:
        raise ToolException(f"{target!r} is neither a connected app nor a website address.")
    saved = await login_saved_on_for_loading(user_id, site)
    if saved is None:
        return f"Cannot sign in to {site}: there is no saved login for it, and only the user can create one."
    return f"A login for {site} was saved on {saved:%Y-%m-%d}: a browser can use it (it may have expired since)."


check_access.handle_tool_error = True

tools = [check_access]
