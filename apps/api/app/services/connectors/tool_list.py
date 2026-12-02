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
_REST_VERBS = {"POST": "Create", "PUT": "Update", "PATCH": "Update", "DELETE": "Delete"}
# Spellings of one subcommand a CLI accepts, folded onto the one shown.
_ALIASES = {"ls": "list"}


def _human_label(command_type: str) -> str:
    """Word a stored approval's command type for a person: "POST /emails" is "Create emails", "pr create" is "Create pr", "api -X DELETE" is "Delete via api"."""
    method, _, path = command_type.partition(" /")
    if path and method in _REST_VERBS:
        return f"{_REST_VERBS[method]} {path}"
    words = [word for word in command_type.split() if not word.startswith("-")]
    if not words:
        return command_type
    *objects, verb = words
    if objects and verb in _REST_VERBS:
        command = " ".join(objects)
        return f"{_REST_VERBS[verb]} via {command}"
    return " ".join([verb.capitalize(), *objects])


def _one_per_command(reads: list[str], group: ConnectorToolGroup) -> list[ConnectorToolEntry]:
    """Show each read once however many spellings the spec lists ("ls" and "list"), the others in its tooltip."""
    spellings: dict[tuple[str, ...], list[str]] = {}
    for read in reads:
        folded = tuple(_ALIASES.get(word, word) for word in read.split())
        spellings.setdefault(folded, []).append(read)
    return [
        ConnectorToolEntry(
            name=next((r for r in forms if r.split()[-1] not in _ALIASES), forms[0]),
            group=group,
            command=", ".join(forms) if len(forms) > 1 else None,
        )
        for forms in spellings.values()
    ]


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
                ConnectorToolEntry(
                    name=_human_label(command.command_type),
                    group=group,
                    command=command.command_type,
                    approval_key=key,
                )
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
        *_one_per_command(reads, read_group),
        *_approved_commands(connector_id, overrides),
    ]
