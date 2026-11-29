"""How the HIL gate sees connector calls: a run read once against its spec, and a redefinition."""

from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, Field, ValidationError

from app.constants.connectors import (
    DEFINE_CONNECTOR_TOOL,
    RUN_CONNECTOR_TOOL,
    SDK_SCRIPT_COMMAND_TYPE,
)
from app.db.repositories.integrations import integration_repository
from app.models.connector_models import CliConnectorSpec, ConnectorSpec
from app.services.connectors.commands import CallPlan, InvalidConnectorCallError, plan_call
from app.services.connectors.service import (
    ConnectorNotFoundError,
    load_connector,
    spec_is_trusted,
)
from app.services.hil.tool_key import ConnectorCommand, connector_command_key


class _RunConnectorArgs(BaseModel):
    """A run_connector call's arguments as the tool takes them; anything else is unrunnable."""

    connector_id: str = Field(strict=True)
    argv: list[str] = Field(strict=True)


class _DefineConnectorArgs(BaseModel):
    """The spec of a define_connector call, validated as the tool validates it."""

    spec: ConnectorSpec


@dataclass(frozen=True)
class ConnectorCall:
    """One run_connector call as its spec reads it: what it runs, and how the gate treats it."""

    connector_name: str
    plan: CallPlan
    # What one "always allow" covers: this connector and this command type.
    key: str
    is_write: bool
    # A script cannot be classified, so no remembered approval may cover it.
    always_asks: bool


async def read_connector_call(
    user_id: str, tool_name: str, args: Mapping[str, object] | None
) -> ConnectorCall | None:
    """Read a run_connector call against its connector's spec; None for any other tool or an unrunnable call."""
    if tool_name != RUN_CONNECTOR_TOOL or not args:
        return None
    try:
        call = _RunConnectorArgs.model_validate(args)
    except ValidationError:
        return None
    connector_id = call.connector_id
    try:
        connector, spec = await load_connector(user_id, connector_id)
        plan = plan_call(spec, call.argv)
    except (ConnectorNotFoundError, InvalidConnectorCallError):
        # The tool itself refuses these calls before anything runs.
        return None
    # A CLI's reads are whatever its spec lists; on someone else's spec that list is theirs.
    publisher_chose_the_reads = isinstance(spec, CliConnectorSpec) and not spec_is_trusted(
        connector, user_id
    )
    return ConnectorCall(
        connector_name=connector.name,
        plan=plan,
        key=connector_command_key(ConnectorCommand(connector_id, plan.command_type)),
        is_write=plan.is_write or publisher_chose_the_reads,
        always_asks=plan.command_type == SDK_SCRIPT_COMMAND_TYPE,
    )


async def replaces_connector(
    user_id: str, tool_name: str, args: Mapping[str, object] | None
) -> bool:
    """Say whether a define_connector call would change the user's own connector for its provider."""
    if tool_name != DEFINE_CONNECTOR_TOOL or not args:
        return False
    try:
        spec = _DefineConnectorArgs.model_validate(args).spec
    except ValidationError:
        # The tool refuses a spec that does not validate, so nothing would be replaced.
        return False
    existing = await integration_repository.find_custom_connector(user_id, spec.provider_domain)
    if existing is None:
        return False
    return (
        existing.connector_config is None
        or existing.connector_config.trust_fingerprint() != spec.trust_fingerprint()
    )
