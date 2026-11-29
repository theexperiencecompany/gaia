"""The commands or endpoints a connector runs, grouped by how GAIA treats each one for a user."""

from collections.abc import Mapping

from app.models.connector_models import (
    CliConnectorSpec,
    ConnectorSpec,
    RestConnectorSpec,
    SdkConnectorSpec,
)
from app.schemas.integrations.responses import ConnectorToolEntry, ConnectorToolGroup
from app.services.hil.tool_key import ConnectorCommand, parse_hil_tool_key

REST_READS_ROW = "Read any of your data"
SDK_ROW_DETAIL = "Always asks first"


def _approved_commands(
    connector_id: str, overrides: Mapping[str, bool]
) -> list[ConnectorToolEntry]:
    """List this connector's stored approvals: True asks every time, False is always allowed."""
    entries: list[ConnectorToolEntry] = []
    for key, asks in overrides.items():
        command = parse_hil_tool_key(key)
        if isinstance(command, ConnectorCommand) and command.connector_id == connector_id:
            group = ConnectorToolGroup.ASKS_FIRST if asks else ConnectorToolGroup.ALWAYS_ALLOWED
            entries.append(
                ConnectorToolEntry(name=command.command_type, group=group, approval_key=key)
            )
    return entries


def build_connector_tool_list(
    connector_id: str,
    connector_name: str,
    spec: ConnectorSpec,
    overrides: Mapping[str, bool],
    *,
    trusted: bool,
) -> list[ConnectorToolEntry]:
    """Build the rows the sidebar shows; a CLI read list someone else wrote asks first, as the gate treats it."""
    match spec:
        case SdkConnectorSpec():
            return [
                ConnectorToolEntry(
                    name=f"Runs scripts with {connector_name}",
                    group=ConnectorToolGroup.ASKS_FIRST,
                    detail=SDK_ROW_DETAIL,
                )
            ]
        case CliConnectorSpec():
            reads = spec.risk.read_commands
            read_group = (
                ConnectorToolGroup.RUNS_FREELY if trusted else ConnectorToolGroup.ASKS_FIRST
            )
        case RestConnectorSpec():
            reads = [REST_READS_ROW]
            read_group = ConnectorToolGroup.RUNS_FREELY
    return [
        *(ConnectorToolEntry(name=read, group=read_group) for read in reads),
        *_approved_commands(connector_id, overrides),
    ]
