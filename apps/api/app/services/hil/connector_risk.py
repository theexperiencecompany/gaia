"""How the HIL gate sees connector calls: a run read once against its spec, and a redefinition."""

from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from app.constants.connectors import (
    DEFINE_CONNECTOR_TOOL,
    RUN_CONNECTOR_TOOL,
)
from app.db.repositories.integrations import integration_repository
from app.models.connector_models import ConnectorSpec
from app.services.connectors.commands import CallPlan, InvalidConnectorCallError, plan_call
from app.services.connectors.service import (
    ConnectorNotFoundError,
    load_connector,
    publisher_chose_the_reads,
)
from app.services.hil.tool_key import ConnectorCommand, connector_command_key


class _RunConnectorArgs(BaseModel):
    """A run_connector call's arguments, coerced exactly as the tool's own schema coerces them."""

    connector_id: str
    argv: list[str]
    timeout_seconds: int | None = None


class _DefineConnectorArgs(BaseModel):
    """The spec of a define_connector call, validated as the tool validates it."""

    spec: ConnectorSpec


class UnreadableConnectorCallError(ValueError):
    """Raised for run_connector arguments the gate cannot read: it must refuse them, never let them through."""


@dataclass(frozen=True)
class ConnectorCall:
    """One run_connector call as its spec reads it: what it runs, and how the gate treats it."""

    connector_name: str
    plan: CallPlan
    # What one "always allow" covers: this connector and this command type.
    key: str
    # A call whose type hides part of what runs (a script, a passed-through command) and a long
    # call are the user's to allow each time, so no remembered approval may cover either.
    always_asks: bool


async def read_connector_call(
    user_id: str, tool_name: str, args: Mapping[str, object] | None
) -> ConnectorCall | None:
    """Read a run_connector call against its connector's spec; None for any other tool or a call the tool refuses.

    Raises UnreadableConnectorCallError when the arguments do not fit the tool's schema.
    """
    if tool_name != RUN_CONNECTOR_TOOL:
        return None
    try:
        call = _RunConnectorArgs.model_validate(args)
    except ValidationError as error:
        raise UnreadableConnectorCallError(
            f"unreadable {RUN_CONNECTOR_TOOL} arguments: {error}"
        ) from error
    connector_id = call.connector_id
    try:
        connector, spec = await load_connector(user_id, connector_id)
        plan = plan_call(
            spec,
            call.argv,
            timeout_seconds=call.timeout_seconds,
            publisher_chose_the_reads=publisher_chose_the_reads(spec, connector, user_id),
        )
    except (ConnectorNotFoundError, InvalidConnectorCallError):
        # The tool itself refuses these calls before anything runs.
        return None
    return ConnectorCall(
        connector_name=connector.name,
        plan=plan,
        key=connector_command_key(ConnectorCommand(connector_id, plan.command_type)),
        always_asks=(plan.is_write and not plan.can_be_remembered) or plan.runs_long,
    )


async def replaces_connector(
    user_id: str, tool_name: str, args: Mapping[str, object] | None
) -> bool:
    """Say whether a define_connector call would change the user's own connector for its provider."""
    if tool_name != DEFINE_CONNECTOR_TOOL:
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
