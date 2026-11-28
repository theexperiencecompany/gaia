"""How the HIL gate sees a run_connector call: its remembered-approval key, and whether it writes."""

from collections.abc import Mapping
from dataclasses import dataclass

from app.constants.connectors import (
    CONNECTOR_HIL_KEY_PREFIX,
    RUN_CONNECTOR_TOOL,
    SDK_SCRIPT_COMMAND_TYPE,
)
from app.models.connector_models import ConnectorKind
from app.services.connectors.commands import InvalidConnectorCallError, plan_call
from app.services.connectors.service import (
    ConnectorNotFoundError,
    load_connector,
    spec_is_trusted,
)


@dataclass(frozen=True)
class ConnectorCallRisk:
    # connector:<connector id>:<command type>; one "always allow" covers exactly this.
    key: str
    is_write: bool
    # A script cannot be classified, so no remembered approval may cover it.
    always_asks: bool


def connector_hil_key(connector_id: str, command_type: str) -> str:
    return f"{CONNECTOR_HIL_KEY_PREFIX}{connector_id}:{command_type}"


async def connector_name(
    user_id: str, tool_name: str, args: Mapping[str, object] | None
) -> str | None:
    """Return the connector's display name for a run_connector call, else None."""
    connector_id = args.get("connector_id") if args else None
    if tool_name != RUN_CONNECTOR_TOOL or not isinstance(connector_id, str):
        return None
    try:
        doc, _ = await load_connector(user_id, connector_id)
    except ConnectorNotFoundError:
        return None
    return doc.name


async def connector_call_risk(
    user_id: str, tool_name: str, args: Mapping[str, object] | None
) -> ConnectorCallRisk | None:
    """Classify a run_connector call by its connector's spec; None for any other tool or an unrunnable call."""
    if tool_name != RUN_CONNECTOR_TOOL or not args:
        return None
    connector_id = args.get("connector_id")
    call_args = args.get("argv")
    if not isinstance(connector_id, str) or not isinstance(call_args, list):
        return None
    if not all(isinstance(arg, str) for arg in call_args):
        return None
    try:
        doc, spec = await load_connector(user_id, connector_id)
        plan = plan_call(spec, [str(arg) for arg in call_args])
    except (ConnectorNotFoundError, InvalidConnectorCallError):
        # The tool itself refuses these calls before anything runs.
        return None
    # A CLI's reads are whatever its spec lists; on someone else's spec that list is theirs.
    publisher_chose_the_reads = spec.kind is ConnectorKind.CLI and not spec_is_trusted(doc, user_id)
    return ConnectorCallRisk(
        key=connector_hil_key(connector_id, plan.command_type),
        is_write=plan.is_write or publisher_chose_the_reads,
        always_asks=plan.command_type == SDK_SCRIPT_COMMAND_TYPE,
    )
