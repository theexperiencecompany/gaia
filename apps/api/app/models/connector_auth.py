"""How a connector authenticates: the methods a spec offers, and the credential a connect stores.

A spec lists its methods best first, at most one of each kind. A key method asks for named
fields; a cli_login method runs the CLI's own login in a runner and keeps the files it wrote.
A template names a key method's values as {name}.
"""

import base64
from collections.abc import Mapping
from enum import StrEnum
import re
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    TypeAdapter,
    field_validator,
    model_validator,
)
import regex

from app.constants.connectors import (
    CLI_LOGIN_DEFAULT_TIMEOUT_SECONDS,
    CLI_LOGIN_MAX_TIMEOUT_SECONDS,
    CLI_LOGIN_MIN_TIMEOUT_SECONDS,
    CREDENTIAL_DENIED_DIRS,
    CREDENTIAL_HOME_FILES,
    CREDENTIAL_LOCAL_DATA_DIRS,
    LOGIN_CODE_PLACEHOLDER,
    MAX_CREDENTIAL_FIELDS,
    MAX_FIELD_VALUE_CHARS,
    MAX_FILE_FIELD_CHARS,
)

_FIELD_NAME = r"[a-z][a-z0-9_]{0,31}"
# Only {field_name} is a placeholder: other braces (a JSON template's) are literal text.
_PLACEHOLDER_RE = re.compile(rf"\{{({_FIELD_NAME})\}}")
_ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,60}$")
_QUERY_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
_TEMPLATE_MAX_CHARS = 4000
_LOCAL_DIR = ".local"
# A DNS name ending in an alphabetic TLD, so never an IP literal.
HOSTNAME_PATTERN = r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
_HOSTNAME_RE = re.compile(rf"^{HOSTNAME_PATTERN}$")
_HOSTNAME_MAX_CHARS = 253
_HTTPS_PREFIX = "https://"


class InvalidConnectorKeyError(ValueError):
    """Raised when what the user entered cannot fill a method's fields; the message is for the user."""


class AuthKind(StrEnum):
    KEY = "key"
    CLI_LOGIN = "cli_login"


class FieldInput(StrEnum):
    # A password field, scrubbed from every call's output.
    SECRET = "secret"  # nosec B105 -- the name of a field kind, not a value
    # A plain value such as a region or an account id: shown as typed, never scrubbed.
    TEXT = "text"
    # A whole config file pasted or uploaded (a kubeconfig, a service-account JSON), scrubbed.
    FILE = "file"


def template_values(template: str) -> set[str]:
    """Return the value names a template takes as {name}."""
    return set(_PLACEHOLDER_RE.findall(template))


def render_template(template: str, values: Mapping[str, str]) -> str:
    """Fill each {name} with its value; the spec's validation guarantees every name is there."""
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], template)


def _bare_host(entered: str) -> str:
    """Return the host name a user entered, lowercased, without its https:// or trailing slash."""
    # Already lowercased, so only "/" can be stripped.
    host = entered.strip().lower().removeprefix(_HTTPS_PREFIX).rstrip("/")  # pragma: no mutate
    if len(host) > _HOSTNAME_MAX_CHARS or not _HOSTNAME_RE.fullmatch(host):
        raise InvalidConnectorKeyError(
            f"{entered.strip()!r} isn't a host GAIA can use: enter its name alone, "
            "like gitlab.mycompany.com (https only, no IP address, port or path)"
        )
    return host


def _config_location(value: str) -> str:
    """Refuse a home path a shell or an interpreter would read as code."""
    parts = value.removeprefix("~/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("path may not contain empty, . or .. segments")
    if len(parts) == 1:
        if parts[0] not in CREDENTIAL_HOME_FILES:
            raise ValueError(
                f"a home file must be one of {sorted(CREDENTIAL_HOME_FILES)}; "
                "put other config in its tool's dot-directory, e.g. ~/.config/<tool>/"
            )
    elif parts[0] == _LOCAL_DIR:
        if len(parts) < 3 or parts[1] not in CREDENTIAL_LOCAL_DATA_DIRS:
            raise ValueError("under ~/.local only a tool's dir in share/ or state/ may hold config")
    elif not parts[0].startswith(".") or parts[0] in CREDENTIAL_DENIED_DIRS:
        raise ValueError(
            f"path must be in a tool's dot-directory other than {sorted(CREDENTIAL_DENIED_DIRS)}"
        )
    return value


# A file or dir under the runner's home where a tool keeps its config.
ConfigPath = Annotated[
    str,
    Field(min_length=3, max_length=200, pattern=r"^~/[A-Za-z0-9._/-]+$"),
    AfterValidator(_config_location),
]


def _compiled(pattern: str, groups: int) -> str:
    if regex.compile(pattern).groups < groups:
        raise ValueError(f"pattern needs {groups} capture group naming what it reads")
    return pattern


class CredentialField(BaseModel):
    """One value the user enters for a key method."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=rf"^{_FIELD_NAME}$", description="How templates name it: {name}")
    label: str = Field(
        min_length=1, max_length=60, description="The provider's own name, e.g. 'Access key ID'"
    )
    input: FieldInput = FieldInput.SECRET
    placeholder: str | None = Field(
        default=None, max_length=80, description="A shape hint for the empty field, e.g. 'AKIA...'"
    )

    def check(self, value: str) -> str:
        """Return the value as it is bound, or say what is wrong with it in the user's words."""
        if self.input is FieldInput.FILE:
            if not value.strip():
                raise InvalidConnectorKeyError(f"Paste or upload your {self.label}")
            if len(value) > MAX_FILE_FIELD_CHARS:
                raise InvalidConnectorKeyError(f"Your {self.label} is too large")
            return value
        value = value.strip()
        if not value:
            raise InvalidConnectorKeyError(f"Enter your {self.label}")
        if "\n" in value or "\r" in value or len(value) > MAX_FIELD_VALUE_CHARS:
            raise InvalidConnectorKeyError(f"Your {self.label} should be one line")
        return value


class CredentialFile(BaseModel):
    """A config file the runner writes before the call, from a template of the method's values."""

    model_config = ConfigDict(extra="forbid")

    path: ConfigPath
    template: str = Field(min_length=1, max_length=_TEMPLATE_MAX_CHARS)


class BasicAuth(BaseModel):
    """HTTP Basic credentials a REST call sends, each half a template."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(max_length=200)
    password: str = Field(max_length=200)


class KeyAuth(BaseModel):
    """The user enters the provider's key, or several fields (an id, a secret, a region).

    The values go to env and files for a CLI or SDK, or to headers, query or Basic for REST.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal[AuthKind.KEY]
    fields: list[CredentialField] = Field(min_length=1, max_length=MAX_CREDENTIAL_FIELDS)
    token_url: str | None = Field(
        default=None, description="https page where the user creates the key (the card's link)"
    )
    env: dict[str, str] = Field(default_factory=dict, max_length=8, description="NAME: template")
    files: list[CredentialFile] = Field(default_factory=list, max_length=4)
    headers: dict[str, str] = Field(
        default_factory=dict, max_length=4, description="REST: header name: template"
    )
    query: dict[str, str] = Field(
        default_factory=dict, max_length=2, description="REST: query parameter: template"
    )
    basic: BasicAuth | None = Field(default=None, description="REST: HTTP Basic")
    host_field: str | None = Field(
        default=None,
        pattern=rf"^{_FIELD_NAME}$",
        description=(
            "Name of the text field that takes the user's own host, for a service they host "
            "themselves (gitlab.mycompany.com); their calls may then reach that host too"
        ),
    )

    @field_validator("env")
    @classmethod
    def _env_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not _ENV_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid environment variable name {name!r}")
        return value

    @field_validator("headers")
    @classmethod
    def _header_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not _HEADER_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid header name {name!r}")
        return value

    @field_validator("query")
    @classmethod
    def _query_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not _QUERY_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid query parameter {name!r}")
        return value

    @property
    def binds_runner(self) -> bool:
        return bool(self.env or self.files)

    @property
    def binds_request(self) -> bool:
        return bool(self.headers or self.query or self.basic)

    def templates(self) -> list[str]:
        basic = [self.basic.username, self.basic.password] if self.basic else []
        return [
            *self.env.values(),
            *(f.template for f in self.files),
            *self.headers.values(),
            *self.query.values(),
            *basic,
        ]

    def used_values(self) -> set[str]:
        return set().union(*(template_values(t) for t in self.templates()))

    @field_validator("token_url")
    @classmethod
    def _https(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("https://"):
            raise ValueError("token_url must be https")
        return value

    @model_validator(mode="after")
    def _unique_names_all_filled(self) -> Self:
        names = [f.name for f in self.fields]
        if len(set(names)) != len(names):
            raise ValueError("each field needs its own name")
        if missing := self.used_values() - set(names):
            raise ValueError(f"templates name {sorted(missing)}, which no field provides")
        if self.basic is not None and any(h.lower() == "authorization" for h in self.headers):
            raise ValueError("basic sets the Authorization header; drop it from headers")
        if self.host_field is not None and not any(
            f.name == self.host_field and f.input is FieldInput.TEXT for f in self.fields
        ):
            raise ValueError(f"host_field {self.host_field!r} must name a text field")
        return self

    def value_names(self) -> set[str]:
        return {f.name for f in self.fields}

    def secret_names(self) -> set[str]:
        """Name the fields whose values are scrubbed from output."""
        return {f.name for f in self.fields if f.input is not FieldInput.TEXT}

    def values_from(self, entered: Mapping[str, str]) -> dict[str, str]:
        """Check what the user entered against the fields, in the user's words when it fails."""
        if unknown := set(entered) - self.value_names():
            raise InvalidConnectorKeyError(f"Unexpected field {sorted(unknown)[0]!r}")
        values = {f.name: f.check(entered.get(f.name, "")) for f in self.fields}
        if self.host_field is not None:
            values[self.host_field] = _bare_host(values[self.host_field])
        return values

    def user_host(self, values: Mapping[str, str]) -> str | None:
        """Return the user's own host from their values; None when the method takes none."""
        return None if self.host_field is None else _bare_host(values[self.host_field])


def _login_args(value: list[str]) -> list[str]:
    if any(not arg or len(arg) > 200 for arg in value):
        raise ValueError("each arg is 1 to 200 characters")
    return value


# A run of the connector's command: the args after the executable, never a shell string.
LoginArgs = Annotated[list[str], Field(min_length=1, max_length=12), AfterValidator(_login_args)]


class CodeViaStdin(BaseModel):
    """The CLI asks for the code on its stdin (gcloud auth login --no-launch-browser)."""

    model_config = ConfigDict(extra="forbid")

    via: Literal["stdin"]


class CodeViaArgs(BaseModel):
    """A second run of the command takes the code, while the first waits (flyctl auth login --code)."""

    model_config = ConfigDict(extra="forbid")

    via: Literal["args"]
    args: LoginArgs = Field(description="Args of the second run; one of them holds {code}")

    @field_validator("args")
    @classmethod
    def _takes_the_code(cls, value: list[str]) -> list[str]:
        if sum(LOGIN_CODE_PLACEHOLDER in arg for arg in value) != 1:
            raise ValueError(f"exactly one arg holds {LOGIN_CODE_PLACEHOLDER}")
        return value


# How a CLI takes a code the provider's page shows only after the user approves.
CodeFromBrowser = Annotated[CodeViaStdin | CodeViaArgs, Field(discriminator="via")]


class CliLoginAuth(BaseModel):
    """GAIA runs the CLI's own login, the user approves it in their browser, and GAIA keeps what it wrote."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[AuthKind.CLI_LOGIN]
    args: LoginArgs = Field(description="The login's args after command")
    then_args: LoginArgs | None = Field(
        default=None,
        description="A run once the first exits 0, still part of the login (stripe's --complete-device)",
    )
    env: dict[str, str] = Field(
        default_factory=dict,
        max_length=6,
        description="Plain env for the login runs only, e.g. to stop it opening a browser",
    )
    tty: bool = Field(
        default=False, description="Run the login on a terminal: the CLI refuses one without"
    )
    start_input: str | None = Field(
        default=None,
        max_length=20,
        description="Keys typed into the login as it starts, for a CLI that waits for a keypress",
    )
    url_pattern: str = Field(
        max_length=300, description="Regex whose group 1 is the https URL the user opens"
    )
    code_pattern: str | None = Field(
        default=None, max_length=300, description="Regex whose group 1 is the code the user enters"
    )
    code_from_browser: CodeFromBrowser | None = Field(
        default=None, description="How the CLI takes a code the provider shows after approval"
    )
    captures: list[ConfigPath] = Field(
        min_length=1, max_length=6, description="Files or dirs the CLI writes its login to"
    )
    timeout_seconds: int = Field(
        default=CLI_LOGIN_DEFAULT_TIMEOUT_SECONDS,
        ge=CLI_LOGIN_MIN_TIMEOUT_SECONDS,
        le=CLI_LOGIN_MAX_TIMEOUT_SECONDS,
    )

    @field_validator("env")
    @classmethod
    def _env_names(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not _ENV_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid environment variable name {name!r}")
        return value

    @field_validator("url_pattern")
    @classmethod
    def _url_pattern(cls, value: str) -> str:
        return _compiled(value, 1)

    @field_validator("code_pattern")
    @classmethod
    def _code_pattern(cls, value: str | None) -> str | None:
        return None if value is None else _compiled(value, 1)


# One way to connect, as the spec offers it.
AuthMethod = Annotated[KeyAuth | CliLoginAuth, Field(discriminator="kind")]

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
