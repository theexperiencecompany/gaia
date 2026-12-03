"""
Integration Management Tools

Tools for listing, connecting, and managing user integrations.
"""

from typing import Annotated, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from app.agents.tools.core.mutations import define_mutation_tool
from app.config.settings import settings
from app.constants.device_bridge import ANDROID_PLATFORM, CAPABILITY_SHELL, CAPABILITY_SMS_OTP
from app.constants.integrations import (
    CONNECT_INTEGRATION_TOOL,
    PUBLISH_INTEGRATION_TOOL,
    UNPUBLISH_INTEGRATION_TOOL,
    ConnectMode,
)
from app.constants.log_tags import LogTag
from app.decorators import with_doc
from app.models.agent_models import agent_configurable, current_stream_writer
from app.models.device import Device
from app.models.device_models import DeviceInfo, DeviceServerInfo, ListDevicesResult
from app.models.integration_card_models import IntegrationListCard, SuggestedIntegrationCard
from app.models.integration_models import (
    ConnectKind,
    ConnectOutcome,
    FindIntegrationsResult,
    FoundIntegration,
)
from app.models.tool_card_registry import tool_card
from app.services.device.bridge import online_device_ids
from app.services.device.device_service import (
    list_device_servers,
    list_devices as list_devices_service,
)
from app.services.device.grants import list_device_grants, not_granted_message
from app.services.device.redaction import redact_otp_text
from app.services.integrations.connect_by_name import connect_by_name
from app.services.integrations.integration_search import (
    find_integrations as find_integrations_service,
)
from app.services.integrations.publish_service import (
    PublishError,
    publish_custom_integration,
    unpublish_custom_integration,
)
from app.services.mcp.device_exec import DeviceExecError, run_device_command
from app.templates.docstrings.integration_tool_docs import (
    ADD_DEVICE,
    APPROVE_DEVICE_PAIRING,
    CONNECT_INTEGRATION,
    FIND_INTEGRATIONS,
    LIST_DEVICES,
    RUN_ON_DEVICE,
)
from app.utils.device_onboarding import request_device_approval, request_device_onboarding
from app.utils.errors import AppError
from app.utils.integration_checker import request_integration_connection
from shared.py.wide_events import log


class _ConfiguredUser(BaseModel):
    """The run's ``user_id``, read off its ``AgentConfigurable``."""

    model_config = ConfigDict(extra="ignore")

    user_id: str | None = None


class PublishIntegrationArgs(BaseModel):
    """The custom integration to publish or unpublish."""

    integration_id: str = Field(
        description="The custom integration's id from find_integrations, e.g. "
        "'e06837fa-13e2-4459-b8cd-d6ce0a9d34f9'. A name alone is not enough."
    )


async def _publish_integration(user_id: str, integration_id: str) -> str:
    try:
        public_url = await publish_custom_integration(integration_id, user_id)
    except PublishError as e:
        raise AppError(message=e.message, status_code=e.status_code) from e
    base = settings.FRONTEND_URL.rstrip("/")
    return f"Published. It is live in the community marketplace at {base}{public_url}"


async def _unpublish_integration(user_id: str, integration_id: str) -> str:
    try:
        await unpublish_custom_integration(integration_id, user_id)
    except PublishError as e:
        raise AppError(message=e.message, status_code=e.status_code) from e
    return "Unpublished. It is no longer listed in the community marketplace."


publish_integration = define_mutation_tool(
    name=PUBLISH_INTEGRATION_TOOL,
    area="integrations",
    description=(
        "Publish a custom MCP integration the user created to the community marketplace, "
        "so other people can find and add it. Only a connected custom integration with tools "
        "can be published. Use it when the user asks to publish, share or list an integration "
        "publicly. The user always approves before it goes live."
    ),
    args_model=PublishIntegrationArgs,
    apply=_publish_integration,
)

unpublish_integration = define_mutation_tool(
    name=UNPUBLISH_INTEGRATION_TOOL,
    area="integrations",
    description=(
        "Remove a custom integration the user published from the community marketplace. Use "
        "it when the user asks to unpublish, unlist or take down an integration they created."
    ),
    args_model=PublishIntegrationArgs,
    apply=_unpublish_integration,
)


def _configured_user_id(config: RunnableConfig) -> str | None:
    return _ConfiguredUser.model_validate(agent_configurable(config)).user_id


def _require_user_id(config: RunnableConfig) -> str:
    user_id = _configured_user_id(config)
    if not user_id:
        raise ValueError("User ID not found in configuration.")
    return user_id


def _is_public(hit: FoundIntegration) -> bool:
    return hit["source"] == "public"


def _suggestion_card(hit: FoundIntegration) -> SuggestedIntegrationCard:
    if hit["slug"] is None:
        raise ValueError(f"public integration {hit['id']} has no slug")
    return SuggestedIntegrationCard(
        id=hit["id"],
        name=hit["name"],
        description=hit["description"],
        category=hit["category"],
        icon_url=hit["icon_url"],
        auth_type=None,
        relevance_score=1.0,
        slug=hit["slug"],
    )


@tool
@with_doc(FIND_INTEGRATIONS)
async def find_integrations(
    config: RunnableConfig,
    query: Annotated[
        str | None,
        "Free-text search such as 'email' or 'project management'. Omit to list every "
        "integration the user has.",
    ] = None,
) -> FindIntegrationsResult:
    log.set(tool={"name": "find_integrations", "action": "find"})
    result: FindIntegrationsResult = await find_integrations_service(
        _require_user_id(config), query or ""
    )

    suggested = [_suggestion_card(hit) for hit in filter(_is_public, result["integrations"])]
    if suggested:
        current_stream_writer()(
            tool_card(
                "integration_list_data",
                IntegrationListCard(has_suggestions=True, suggested=suggested),
            )
        )
    return result


def _distinct_names(integration_ids: list[str] | str) -> list[str]:
    """The requested names or ids, trimmed, without blanks or repeats (compared case-insensitively)."""
    # The Pydantic args_schema declares list[str], but a direct/programmatic
    # invocation can still hand this a bare string.
    names = [integration_ids] if isinstance(integration_ids, str) else integration_ids
    distinct: dict[str, str] = {}
    for name in names:
        if name.strip():
            distinct.setdefault(name.strip().casefold(), name.strip())
    return list(distinct.values())


@tool
@with_doc(CONNECT_INTEGRATION)
async def connect_integration(
    integration_ids: Annotated[
        list[str],
        "Names or ids of the apps to connect (e.g., ['gmail', 'notion', 'twitter']). With "
        "server_url: exactly one entry, the server's display name.",
    ],
    config: RunnableConfig,
    mode: Annotated[
        ConnectMode,
        "'connect' (default), 'add_account' for another account on an integration they "
        "already have, or 'reconnect' when they ask to reconnect or refresh access.",
    ] = ConnectMode.CONNECT,
    account: Annotated[
        str | None,
        "With mode='reconnect': the expired account to sign back in, by its listed name. "
        "Omit it when only one account lost its connection.",
    ] = None,
    server_url: Annotated[
        str | None,
        "The exact MCP endpoint URL of a custom server. Pass it whenever the user gives you "
        "a server link, in the same call; it wins over the name lookup. Never guess it.",
    ] = None,
) -> str:
    log.set(tool={"name": CONNECT_INTEGRATION_TOOL, "action": "connect", "mode": mode})
    user_id = _require_user_id(config)
    names = _distinct_names(cast("list[str] | str", integration_ids))
    if server_url is not None and len(names) != 1:
        return (
            "server_url connects one custom MCP server: pass exactly one entry in "
            "integration_ids, the server's display name (e.g. ['Sentry'])."
        )

    writer = current_stream_writer()
    results: list[str] = []
    needing_connection: list[ConnectOutcome] = []
    for name in names:
        outcome = await connect_by_name(user_id, name, server_url, mode, account)
        if outcome.kind is ConnectKind.NEEDS_CONNECTION:
            needing_connection.append(outcome)
        else:
            results.append(outcome.message)

    for outcome in needing_connection:
        if outcome.integration_id is None:
            raise RuntimeError(f"{outcome.integration_name} needs a connection but has no id")
        writer({"progress": f"Initiating {outcome.integration_name} connection..."})
        results.append(
            await request_integration_connection(
                outcome.integration_id,
                outcome.integration_name,
                user_id,
                mode=outcome.mode,
                account=outcome.account,
            )
        )

    return "\n".join(results) if results else "No integrations to connect."


@tool
@with_doc(LIST_DEVICES)
async def list_devices(config: RunnableConfig) -> ListDevicesResult | str:
    try:
        log.set(tool={"name": "list_devices", "action": "list"})
        user_id = _configured_user_id(config)
        if not user_id:
            return "Error: User ID not found in configuration."

        devices = await list_devices_service(user_id)
        device_ids = [d.id for d in devices]
        online = await online_device_ids(device_ids)
        servers_by_device = await list_device_servers(device_ids)

        return ListDevicesResult(
            devices=[
                DeviceInfo(
                    id=d.id,
                    name=d.name,
                    platform=d.platform,
                    online=d.id in online,
                    last_seen_at=d.last_seen_at.isoformat() if d.last_seen_at else None,
                    servers=[
                        DeviceServerInfo(
                            server_key=s.server_key,
                            display_name=s.display_name,
                            integration_id=s.integration_id,
                            kind=s.kind,
                            status=s.status.value,
                            tools_synced_at=(
                                s.tools_synced_at.isoformat() if s.tools_synced_at else None
                            ),
                        )
                        for s in servers_by_device.get(d.id, [])
                    ],
                )
                for d in devices
            ]
        )
    except Exception as e:
        log.error(f"{LogTag.TOOL} Error listing devices", error_type=type(e).__name__)
        return f"Error listing devices: {e!s}"


@tool
@with_doc(ADD_DEVICE)
async def add_device() -> str:
    log.set(tool={"name": "add_device", "action": "onboard"})
    return request_device_onboarding()


@tool
@with_doc(APPROVE_DEVICE_PAIRING)
async def approve_device_pairing(user_code: str) -> str:
    log.set(tool={"name": "approve_device_pairing", "action": "surface_approval"})
    code = (user_code or "").strip()
    if not code:
        return (
            "Ask the user for the pairing code that `gaia bridge login` printed, "
            "then call this again with it."
        )
    return request_device_approval(code)


def _full_disk_access_hint(device: Device) -> str:
    """Guidance appended when a device command hits a macOS TCC (privacy) block.

    The grantee differs by client: the desktop app is itself the grantee (reopen
    it), while the CLI daemon inherits its terminal's grant (restart it)."""
    if device.client == "desktop":
        fix = (
            "This device is the GAIA desktop app. Tell the user to grant it Full Disk "
            "Access in System Settings > Privacy & Security > Full Disk Access (enable "
            "GAIA), then reopen the app. The grant carries into the commands it runs."
        )
    else:
        fix = (
            "This device is the gaia CLI. Tell the user to grant their terminal Full Disk "
            "Access in System Settings > Privacy & Security > Full Disk Access, then "
            "restart the bridge with `gaia bridge down && gaia bridge up`."
        )
    return (
        "\nmacOS blocked this path with its privacy protection (TCC); you cannot grant "
        f"this yourself. {fix} They can open that pane with "
        '`open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"`.'
    )


@tool
@with_doc(RUN_ON_DEVICE)
async def run_on_device(device_id: str, command: str, config: RunnableConfig) -> str:
    log.set(tool={"name": "run_on_device", "action": "exec"})
    user_id = _configured_user_id(config)
    if not user_id:
        return "Error: User ID not found in configuration."

    # Authz: the device must belong to this user. Never trust a device_id the
    # model produced — a wrong or spoofed id must not reach another user's machine.
    devices = await list_devices_service(user_id)
    device = next((d for d in devices if d.id == device_id), None)
    if device is None:
        return (
            f"No device '{device_id}' is linked to your account. "
            "Call list_devices to see your paired machines and their ids."
        )

    grants = await list_device_grants(device_id)
    if CAPABILITY_SHELL not in grants:
        return not_granted_message(CAPABILITY_SHELL)

    device_platform = getattr(device, "platform", None)
    try:
        result = await run_device_command(device_id, command, platform=device_platform)
    except DeviceExecError as e:
        return f"Could not run the command: {e}"
    except Exception as e:
        log.error(f"{LogTag.TOOL} Error running command on device", error_type=type(e).__name__)
        return f"Error running the command: {e!s}"

    allow_otp = CAPABILITY_SMS_OTP in grants
    stdout = redact_otp_text(result.stdout, allow_otp=allow_otp)
    stderr = redact_otp_text(result.stderr, allow_otp=allow_otp)
    parts = [f"exit code: {result.exit_code}"]
    if stdout:
        parts.append(f"--- stdout ---\n{stdout}")
    if stderr:
        parts.append(f"--- stderr ---\n{stderr}")
    if not stdout and not stderr:
        parts.append("(no output)")
    if result.truncated:
        parts.append("(output truncated: command produced more than the cap)")
    # macOS TCC denies protected folders (Downloads/Desktop/Documents) without Full
    # Disk Access: reopen the desktop app (grantee) or restart the CLI daemon
    # (inherits its grant). Checks `result.stderr` first, not `(stderr or "")`, to kill a None-vs-"" mutant.
    if (
        result.stderr
        and "operation not permitted" in result.stderr.lower()
        and device_platform != ANDROID_PLATFORM
    ):
        parts.append(_full_disk_access_hint(device))
    return "\n".join(parts)


# Export all tools
tools = [
    find_integrations,
    connect_integration,
    publish_integration,
    unpublish_integration,
    list_devices,
    add_device,
    approve_device_pairing,
    run_on_device,
]
