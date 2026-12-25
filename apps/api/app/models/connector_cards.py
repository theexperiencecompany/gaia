"""A connector as its connect card shows it, before the user hands over a credential."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.constants.connectors import MCP_TOKEN_FIELD
from app.models.connector_auth import AuthKind, CliLoginAuth, CredentialField, FieldInput, KeyAuth
from app.models.connector_models import CliConnectorSpec, ConnectorSpec, SdkConnectorSpec
from app.models.connector_packages import InstallPackage
from app.models.connector_sdk import sdk_command_shape


class _CardModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)


class KeyMethodCard(_CardModel):
    """A key method as the card draws it: one input per field, and where the user gets the key."""

    kind: Literal[AuthKind.KEY] = AuthKind.KEY
    fields: list[CredentialField]
    token_url: str | None = None
    # The field whose value is the user's own host: the credential is sent there too.
    host_field: str | None = None


class CliLoginMethodCard(_CardModel):
    """A CLI login as the card names it: the command GAIA runs for the user."""

    kind: Literal[AuthKind.CLI_LOGIN] = AuthKind.CLI_LOGIN
    command: str


MethodCard = Annotated[KeyMethodCard | CliLoginMethodCard, Field(discriminator="kind")]


class ConnectorCardInfo(_CardModel):
    """What a connector's connect card shows before the user hands over a credential."""

    capability: str
    # Every host the credential can reach; the card lists them verbatim.
    allowed_hosts: list[str]
    # Best first: the card offers the first and a chooser when there are more.
    methods: list[MethodCard]
    # An agent-drafted or published spec only: GAIA vouches for a catalog one's install and command.
    # A REST connector runs no command, so it has none: its hosts are the card's reach line.
    installs: list[str] = Field(default_factory=list)
    command: str | None = None

    @classmethod
    def from_spec(cls, spec: ConnectorSpec, *, from_catalog: bool) -> "ConnectorCardInfo":
        return cls(
            capability=spec.capability,
            allowed_hosts=spec.allowed_hosts,
            methods=_method_cards(spec),
            installs=[]
            if from_catalog
            else [line for package in spec.install for line in _install_lines(package)],
            command=None if from_catalog else _command_shape(spec),
        )


_MCP_TOKEN_METHOD = KeyMethodCard(
    fields=[CredentialField(name=MCP_TOKEN_FIELD, label="API token", input=FieldInput.SECRET)]
)


def connect_methods(connector: ConnectorCardInfo | None, auth_type: str | None) -> list[MethodCard]:
    """The ways to connect an integration, best first: a connector's own, or the one token of a bearer MCP server."""
    if connector is not None:
        return connector.methods
    return [_MCP_TOKEN_METHOD] if auth_type == "bearer" else []


def _method_cards(spec: ConnectorSpec) -> list[MethodCard]:
    """Draw each method the spec offers; only a CLI spec may offer a cli_login."""
    cards: list[MethodCard] = []
    for method in spec.auth:
        match method:
            case KeyAuth():
                cards.append(
                    KeyMethodCard(
                        fields=method.fields,
                        token_url=method.token_url,
                        host_field=method.host_field,
                    )
                )
            case CliLoginAuth():
                if isinstance(spec, CliConnectorSpec):
                    cards.append(CliLoginMethodCard(command=" ".join([spec.command, *method.args])))
    return cards


def _install_lines(package: InstallPackage) -> list[str]:
    """Name the package as the card lists it; a script also shows every command it runs."""
    return [f"{package.name} {package.version}", *package.commands]


def _command_shape(spec: ConnectorSpec) -> str | None:
    if isinstance(spec, CliConnectorSpec):
        return f"{spec.command} ..."
    if isinstance(spec, SdkConnectorSpec):
        return sdk_command_shape(spec.sdk_runtime)
    return None
