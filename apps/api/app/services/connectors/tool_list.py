"""What a connector can do as its author named it, grouped by how GAIA treats each call for a user."""

from collections.abc import Mapping

from app.models.connector_models import (
    CliConnectorSpec,
    ConnectorAction,
    ConnectorSpec,
    SdkConnectorSpec,
)
from app.schemas.integrations.responses import ConnectorToolEntry, ConnectorToolGroup
from app.services.connectors.commands import plan_action
from app.services.hil.tool_key import ConnectorCommand, parse_hil_tool_key

OTHER_READS_ROW = "Anything else it can read"
OTHER_CHANGES_ROW = "Anything else that makes a change"


def _entry(action: ConnectorAction, group: ConnectorToolGroup) -> ConnectorToolEntry:
    return ConnectorToolEntry(name=action.label, group=group, command=action.call)


def _stored_approvals(
    connector_id: str, spec: ConnectorSpec, overrides: Mapping[str, bool]
) -> list[ConnectorToolEntry]:
    """List this connector's stored approvals: True asks every time, False is always allowed.

    One approval covers a kind of change, so it takes an action's name only when it covers that one alone.
    """
    covered: dict[str, list[str]] = {}
    for action in spec.actions:
        covered.setdefault(plan_action(spec, action).command_type, []).append(action.label)
    entries: list[ConnectorToolEntry] = []
    for key, asks in overrides.items():
        command = parse_hil_tool_key(key)
        if isinstance(command, ConnectorCommand) and command.connector_id == connector_id:
            labels = covered.get(command.command_type, [])
            entries.append(
                ConnectorToolEntry(
                    name=labels[0] if len(labels) == 1 else command.command_type,
                    group=ConnectorToolGroup.ASKS_FIRST
                    if asks
                    else ConnectorToolGroup.ALWAYS_ALLOWED,
                    command=command.command_type,
                    approval_key=key,
                )
            )
    return entries


def build_connector_tool_list(
    connector_id: str, spec: ConnectorSpec, overrides: Mapping[str, bool], *, trusted: bool
) -> list[ConnectorToolEntry]:
    """Build the rows the sidebar shows; the call decides each row's group, never its label.

    A CLI read list someone else wrote asks first, as the gate treats it.
    """
    if isinstance(spec, SdkConnectorSpec):
        return [_entry(action, ConnectorToolGroup.ASKS_FIRST) for action in spec.actions]
    reads_ask = isinstance(spec, CliConnectorSpec) and not trusted
    approved = _stored_approvals(connector_id, spec, overrides)
    decided = {entry.name for entry in approved}
    rows = [
        _entry(
            action,
            ConnectorToolGroup.ASKS_FIRST
            if reads_ask or plan_action(spec, action).writes
            else ConnectorToolGroup.RUNS_FREELY,
        )
        for action in spec.actions
        if action.label not in decided
    ]
    reads = [row for row in rows if row.group == ConnectorToolGroup.RUNS_FREELY]
    if not reads_ask:
        reads.append(ConnectorToolEntry(name=OTHER_READS_ROW, group=ConnectorToolGroup.RUNS_FREELY))
    return [
        *reads,
        *(row for row in rows if row.group == ConnectorToolGroup.ASKS_FIRST),
        *approved,
        ConnectorToolEntry(name=OTHER_CHANGES_ROW, group=ConnectorToolGroup.ASKS_FIRST),
    ]
