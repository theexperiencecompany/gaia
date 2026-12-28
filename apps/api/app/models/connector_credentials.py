"""The credential a user's connect stores, encrypted, for one connector: entered values or login files."""

import base64
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer, TypeAdapter

from app.constants.connectors import MAX_CREDENTIAL_FIELDS
from app.models.connector_auth import AuthKind

# A credential's values never reach a repr or a validation error's text.
_CREDENTIAL_CONFIG = ConfigDict(extra="forbid", hide_input_in_errors=True)


class KeyCredential(BaseModel):
    """What the user entered into a key method's fields, by field name."""

    model_config = _CREDENTIAL_CONFIG

    kind: Literal[AuthKind.KEY] = AuthKind.KEY
    values: dict[str, str] = Field(max_length=MAX_CREDENTIAL_FIELDS, repr=False)


def _from_base64(value: object) -> object:
    return base64.b64decode(value, validate=True) if isinstance(value, str) else value


# A file's raw bytes, base64 on the JSON boundary only: a CLI's token store may be binary (sqlite).
FileBytes = Annotated[
    bytes,
    BeforeValidator(_from_base64),
    PlainSerializer(lambda value: base64.b64encode(value).decode(), when_used="json"),
]


class CliLoginCredential(BaseModel):
    """The files a CLI's own login wrote, by ~/ path, restored before each call and kept current."""

    model_config = _CREDENTIAL_CONFIG

    kind: Literal[AuthKind.CLI_LOGIN] = AuthKind.CLI_LOGIN
    files: dict[str, FileBytes] = Field(repr=False)


# What a user's connect stores, encrypted, for one connector.
ConnectorCredential = Annotated[KeyCredential | CliLoginCredential, Field(discriminator="kind")]
_CREDENTIAL: TypeAdapter[ConnectorCredential] = TypeAdapter(
    ConnectorCredential, config=_CREDENTIAL_CONFIG
)


def dump_credential(credential: ConnectorCredential) -> str:
    """Serialize a credential for the encrypted store."""
    return _CREDENTIAL.dump_json(credential).decode()


def load_credential(stored: str) -> ConnectorCredential:
    """Parse a credential the encrypted store returned."""
    return _CREDENTIAL.validate_json(stored)
