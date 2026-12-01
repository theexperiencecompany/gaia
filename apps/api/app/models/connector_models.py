"""A connector: any CLI, REST API or SDK GAIA runs with the user's credential, described as data.

CLI, REST and SDK are the three shapes of one spec, told apart by kind. Each call runs in a fresh runner that
holds the credential for that one call (see app/services/connectors/). How the user connects is the spec's
auth methods (see app/models/connector_auth.py).
"""

from collections.abc import Mapping, Sequence
from enum import StrEnum
import hashlib
import re
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.main import IncEx
import regex

from app.constants.connectors import (
    CONNECTOR_GUIDANCE_MAX_CHARS,
    MAX_AUTH_METHODS,
    MAX_CONNECTOR_HOSTS,
    MAX_CONNECTOR_PACKAGES,
    MAX_INSTALL_COMMAND_CHARS,
    MAX_INSTALL_COMMANDS,
    MCP_TOKEN_FIELD,
)
from app.models.connector_auth import (
    HOSTNAME_PATTERN,
    AuthKind,
    AuthMethod,
    CliLoginAuth,
    ConnectorCredential,
    CredentialField,
    FieldInput,
    InvalidConnectorKeyError,
    KeyAuth,
    KeyCredential,
    template_values,
)

_HOST_RE = re.compile(rf"^(\*\.)?{HOSTNAME_PATTERN}$")
_PINNED_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}$")
_COMMAND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DNS_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)
# Stands in for an account's value when a host template is checked against allowed_hosts.
_SAMPLE_ACCOUNT = "account"
_WILDCARD = "*."
_HTTPS = "https://"
# A base_url host that is one {field} and nothing else: the user's own host.
_WHOLE_HOST_RE = re.compile(r"^\{([a-z][a-z0-9_]{0,31})\}$")
# Fields only the connect card reads. Capability and usage steer the model on every later run,
# so changing them needs the user's yes on the card, as a change of reach does.
_CARD_ONLY_FIELD_KEYS: IncEx = {"label", "placeholder"}
_CARD_ONLY_METHOD_KEYS: dict[str, IncEx | bool] = {
    "token_url": True,  # nosec B105 -- excludes a field from a dump, holds no value
    "fields": {"__all__": _CARD_ONLY_FIELD_KEYS},
}
_COSMETIC_FIELDS: IncEx = {"auth": {"__all__": _CARD_ONLY_METHOD_KEYS}}


def host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    """Say whether a host is listed; "*.x.com" covers subdomains only, as E2B's allowlist does."""
    return any(
        host.endswith(pattern.removeprefix("*"))
        if pattern.startswith(_WILDCARD)
        else host == pattern
        for pattern in allowed_hosts
    )


class ConnectorKind(StrEnum):
    CLI = "cli"
    REST = "rest"
    SDK = "sdk"


class PackageManager(StrEnum):
    NPM = "npm"
    PIP = "pip"
    BINARY = "binary"
    APT = "apt"
    # Shell commands of a drafted connector's own; a catalog connector never installs this way.
    SCRIPT = "script"


class CpuArch(StrEnum):
    AMD64 = "amd64"
    ARM64 = "arm64"


class SdkRuntime(StrEnum):
    PYTHON = "python"
    NODE = "node"


class InstallPackage(BaseModel):
    """One pinned package the runner installs before the call; a binary is checksummed.

    A catalog npm or pip package also installs from a hashed lock of its transitive dependencies.
    A drafted connector's package has no lock: only its top-level version is pinned. A script
    is a drafted connector's own shell commands, for a tool no package manager installs.
    """

    model_config = ConfigDict(extra="forbid")

    manager: PackageManager
    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9@/._-]+$")
    version: str = Field(
        description="Exact version; ranges are refused. Script: the version its commands install"
    )
    url: str | None = Field(default=None, description="Binary: https URL of the archive or file")
    sha256: str | None = Field(default=None, description="Binary: SHA-256 of the downloaded file")
    archive_member: str | None = Field(
        default=None,
        description="Binary inside a .tar.gz/.zip: path of the executable within it",
        pattern=r"^[A-Za-z0-9._/-]+$",
    )
    arch: CpuArch | None = Field(
        default=None,
        description="Binary: the CPU it is built for; list one package per arch (cloud is amd64)",
    )
    commands: list[Annotated[str, Field(min_length=1, max_length=MAX_INSTALL_COMMAND_CHARS)]] = (
        Field(
            default_factory=list,
            max_length=MAX_INSTALL_COMMANDS,
            description=(
                "Script: bash lines run in order as root, with the network open and no "
                "credential present; they must leave the tool on PATH for every user"
            ),
        )
    )

    @field_validator("version")
    @classmethod
    def _pinned(cls, value: str) -> str:
        if not _PINNED_VERSION_RE.fullmatch(value) or value.lower() == "latest":
            raise ValueError(f"version must be one exact version, got {value!r}")
        return value

    @model_validator(mode="after")
    def _binary_is_verifiable(self) -> Self:
        if self.manager is PackageManager.BINARY:
            if not self.url or not self.url.startswith("https://"):
                raise ValueError("a binary package needs an https url")
            if not self.sha256 or not _SHA256_RE.fullmatch(self.sha256):
                raise ValueError("a binary package needs its lowercase hex sha256")
        elif self.url or self.sha256 or self.archive_member or self.arch:
            raise ValueError("url, sha256 and archive_member apply to binary packages only")
        if self.manager is PackageManager.SCRIPT:
            if not self.commands or any("\0" in command for command in self.commands):
                raise ValueError("a script package needs its commands, free of NUL bytes")
        elif self.commands:
            raise ValueError("commands apply to script packages only")
        return self


class UsageDocs(BaseModel):
    """What activation loads into the agent's context."""

    model_config = ConfigDict(extra="forbid")

    help_args: list[str] = Field(default_factory=lambda: ["--help"], max_length=6)
    json_flag: str | None = Field(default=None, max_length=40)
    guidance: str = Field(default="", max_length=CONNECTOR_GUIDANCE_MAX_CHARS)


class RiskRules(BaseModel):
    """Which calls read. Anything not proven a read is a write, and asks once per command type."""

    model_config = ConfigDict(extra="forbid")

    read_commands: list[str] = Field(
        default_factory=list,
        max_length=60,
        description='CLI subcommand prefixes that only read, e.g. "repo list", "api"',
    )
    write_flags: list[str] = Field(
        default_factory=list,
        max_length=20,
        description='Flags that make any command a write, e.g. "-X", "--method"',
    )


class IdentityExtractor(BaseModel):
    """How the verify call's stdout names the account: a JSON dot path, else a regex group."""

    model_config = ConfigDict(extra="forbid")

    json_path: str | None = Field(default=None, max_length=120, pattern=r"^[A-Za-z0-9_.\-]+$")
    regex: str | None = Field(default=None, max_length=200)

    @field_validator("regex")
    @classmethod
    def _compiles(cls, value: str | None) -> str | None:
        if value is not None:
            if regex.compile(value).groups < 1:
                raise ValueError("regex needs one capture group naming the account")
        return value


class VerifySpec(BaseModel):
    """A read-only call proving the credential works, and where its output names the account."""

    model_config = ConfigDict(extra="forbid")

    args: list[str] = Field(min_length=1, max_length=20)
    identity: IdentityExtractor = Field(default_factory=IdentityExtractor)


class RestConfig(BaseModel):
    """REST preset: GAIA's request helper fixes the base URL, so the credential only reaches its host."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(
        min_length=9,
        max_length=200,
        description=(
            "May start its host with one text field of the key method, e.g. "
            "https://{app_id}-dsn.algolia.net or https://{subdomain}.zendesk.com, or take its "
            "whole host from the key's host_field, e.g. https://{host}/api/v4"
        ),
    )

    @field_validator("base_url")
    @classmethod
    def _https_base(cls, value: str) -> str:
        if not value.startswith(_HTTPS):
            raise ValueError("base_url must be https")
        host, _, path = value.removeprefix(_HTTPS).partition("/")
        if _WHOLE_HOST_RE.fullmatch(host):
            if "{" in path:
                raise ValueError("base_url takes its {field} once, as its whole host")
            return value.rstrip("/")
        # The scheme holds no "." or "{", so it rides along in the first label harmlessly.
        first_label, _, rest = value.partition(".")
        names = template_values(first_label)
        stripped = first_label
        for name in names:
            # Any brace-free stand-in passes the same urls.
            stripped = stripped.replace(f"{{{name}}}", "", 1)  # pragma: no mutate
        if "{" in rest or "{" in stripped or len(names) > 1:
            raise ValueError("base_url takes one {field}, once, in its host's first label")
        return value.rstrip("/")

    @property
    def _host(self) -> str:
        return self.base_url.removeprefix(_HTTPS).partition("/")[0]

    @property
    def host_value(self) -> str | None:
        """Name the field the whole host comes from: the user's own host."""
        match = _WHOLE_HOST_RE.fullmatch(self._host)
        return None if match is None else match.group(1)

    @property
    def account_value(self) -> str | None:
        """Name the field the host's first label is templated on, if any."""
        if self.host_value is not None:
            return None
        return next(iter(template_values(self._host.partition(".")[0])), None)

    def base_url_for(self, values: Mapping[str, str]) -> str:
        """Fill the host template: a whole host as the key method checked it, else one DNS label."""
        if (host := self.host_value) is not None:
            return self.base_url.replace(f"{{{host}}}", values[host])
        name = self.account_value
        if name is None:
            return self.base_url
        account = values[name]
        if not _DNS_LABEL_RE.fullmatch(account):
            raise InvalidConnectorKeyError(
                f"{account!r} can't name a host: use letters, digits and inner hyphens only"
            )
        return self.base_url.replace(f"{{{name}}}", account.lower())


class _ConnectorSpecBase(BaseModel):
    """What every connector preset shares: the provider, the install, how to connect, the reach."""

    model_config = ConfigDict(extra="forbid")

    provider_domain: str = Field(description="The provider's own registrable domain, e.g. fly.io")
    capability: str = Field(
        min_length=1, max_length=140, description="One line: what GAIA can do with it"
    )
    install: list[InstallPackage] = Field(default_factory=list, max_length=MAX_CONNECTOR_PACKAGES)
    auth: list[AuthMethod] = Field(
        min_length=1,
        max_length=MAX_AUTH_METHODS,
        description="Ways to connect, best first: the card offers the first and lets the user pick",
    )
    usage: UsageDocs = Field(default_factory=UsageDocs)
    risk: RiskRules = Field(default_factory=RiskRules)
    allowed_hosts: list[str] = Field(min_length=1, max_length=MAX_CONNECTOR_HOSTS)
    verify: VerifySpec

    @field_validator("provider_domain")
    @classmethod
    def _domain(cls, value: str) -> str:
        value = value.lower().strip()
        if value.startswith("*.") or not _HOST_RE.fullmatch(value):
            raise ValueError(f"invalid provider domain {value!r}")
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def _hosts(cls, value: list[str]) -> list[str]:
        hosts = [host.lower().strip() for host in value]
        for host in hosts:
            if not _HOST_RE.fullmatch(host):
                raise ValueError(f"invalid host {host!r}")
        return sorted(set(hosts))

    @field_validator("auth")
    @classmethod
    def _one_method_per_kind(cls, value: list[AuthMethod]) -> list[AuthMethod]:
        kinds = [method.kind for method in value]
        if len(set(kinds)) != len(kinds):
            raise ValueError("offer each auth kind once")
        return value

    @model_validator(mode="after")
    def _key_fields_are_bound(self) -> Self:
        if self.key is not None:
            unused = self.key.secret_names() - self.key.used_values() - self._host_values()
            if unused:
                raise ValueError(f"key fields {sorted(unused)} are asked for but bound nowhere")
        return self

    def _host_values(self) -> set[str]:
        """Name the values a REST host template takes; none for a CLI or SDK."""
        return set()

    @property
    def key(self) -> KeyAuth | None:
        """The key method, when the spec offers one."""
        return next((m for m in self.auth if isinstance(m, KeyAuth)), None)

    @property
    def cli_login(self) -> CliLoginAuth | None:
        """The CLI login method, when the spec offers one."""
        return next((m for m in self.auth if isinstance(m, CliLoginAuth)), None)

    def user_hosts(self, credential: ConnectorCredential) -> list[str]:
        """Return the user's own host, when the key method takes one and they connected with it."""
        if self.key is None or not isinstance(credential, KeyCredential):
            return []
        host = self.key.user_host(credential.values)
        return [] if host is None else [host]

    def missing_builds(self) -> dict[str, list[str]]:
        """Name each binary with no build for some runner CPU: cloud runs amd64, self-host may be arm64.

        Checked where a connector is defined, never on load, so a saved one stays readable.
        """
        builds: dict[str, set[CpuArch]] = {}
        for package in self.install:
            if package.arch is not None:
                builds.setdefault(package.name, set()).add(package.arch)
        return {
            name: sorted(arch.value for arch in set(CpuArch) - arches)
            for name, arches in builds.items()
            if set(CpuArch) - arches
        }

    def hosts_outside_provider(self) -> list[str]:
        """Return the allowed hosts that are not the provider's domain or one of its subdomains."""
        domain = self.provider_domain
        return [
            host
            for host in self.allowed_hosts
            if host != domain and not host.endswith(f".{domain}")
        ]

    def trust_fingerprint(self) -> str:
        """Hash everything a user's connect covers: what runs with the credential, where it goes, what steers the model."""
        canonical = self.model_dump_json(exclude=_COSMETIC_FIELDS)
        return hashlib.sha256(canonical.encode()).hexdigest()


class _RunsInRunner(_ConnectorSpecBase):
    """A preset whose own code reads the credential, so a key method names env vars or files for it."""

    @model_validator(mode="after")
    def _key_binds_the_runner(self) -> Self:
        if self.key is not None:
            if self.key.binds_request:
                raise ValueError("a key here goes in env or files, not headers, query or basic")
            if not self.key.binds_runner:
                raise ValueError("bind the key's fields to an env var or file")
        return self


class CliConnectorSpec(_RunsInRunner):
    """A CLI: the agent passes the args after the executable, never a shell string."""

    kind: Literal[ConnectorKind.CLI]
    command: str = Field(
        pattern=_COMMAND_RE.pattern, description="The executable the args run against"
    )


class RestConnectorSpec(_ConnectorSpecBase):
    """A REST API: GAIA's request helper holds the credential and fixes the base URL."""

    kind: Literal[ConnectorKind.REST]
    rest: RestConfig

    @model_validator(mode="after")
    def _credential_reaches_only_the_base_url(self) -> Self:
        key = self.key
        if self.cli_login is not None or key is None:
            raise ValueError("a rest connector connects with a key method only")
        if key.binds_runner:
            raise ValueError("a rest connector's key goes in headers, query or basic")
        if not key.binds_request:
            raise ValueError("bind the key's fields to a header, query or basic")
        if (host := self.rest.host_value) is not None:
            if key.host_field != host:
                raise ValueError(f"base_url's {{{host}}} must be the key method's host_field")
            return self
        if (account := self.rest.account_value) is not None:
            field = next((f for f in key.fields if f.name == account), None)
            if field is None or field.input is not FieldInput.TEXT:
                raise ValueError(f"base_url's {{{account}}} must be a text field of the key method")
        base_host = (
            urlsplit(
                self.rest.base_url_for(dict.fromkeys(self._host_values(), _SAMPLE_ACCOUNT))
            ).hostname
            or ""
        )
        if not host_allowed(base_host, self.allowed_hosts):
            raise ValueError(f"rest.base_url's host {base_host!r} must be in allowed_hosts")
        return self

    def _host_values(self) -> set[str]:
        return {name for name in (self.rest.account_value, self.rest.host_value) if name}

    def base_url(self, values: Mapping[str, str]) -> str:
        """Return the base URL a call goes to with these values: the user's own host, else one in allowed_hosts."""
        if (name := self.rest.host_value) is not None and self.key is not None:
            # A whole-host spec always names its host_field, so the host is never None.
            host = self.key.user_host(values) or ""  # pragma: no mutate
            return self.rest.base_url_for({name: host})
        url = self.rest.base_url_for(values)
        host = urlsplit(url).hostname or ""  # pragma: no mutate — define time proved a host exists
        if not host_allowed(host, self.allowed_hosts):
            raise InvalidConnectorKeyError(f"that makes a host, {host!r}, outside allowed_hosts")
        return url


class SdkConnectorSpec(_RunsInRunner):
    """An SDK: the agent passes a script the runtime's interpreter runs with the installed packages."""

    kind: Literal[ConnectorKind.SDK]
    sdk_runtime: SdkRuntime

    @model_validator(mode="after")
    def _no_cli_login(self) -> Self:
        if self.cli_login is not None:
            raise ValueError("cli_login needs a CLI connector")
        return self


# Everything GAIA needs to install, authenticate, run, classify and verify one connector.
ConnectorSpec = Annotated[
    CliConnectorSpec | RestConnectorSpec | SdkConnectorSpec, Field(discriminator="kind")
]
_CONNECTOR_SPEC: TypeAdapter[ConnectorSpec] = TypeAdapter(ConnectorSpec)


def parse_connector_spec(data: object) -> ConnectorSpec:
    """Validate a spec the agent or the catalog wrote: an unknown field is refused, not dropped."""
    return _CONNECTOR_SPEC.validate_python(data)


def _read_stored_spec(value: object) -> object:
    # A stored spec outlives the schema that wrote it: a field since removed must not fail the read.
    if isinstance(value, dict):
        return _CONNECTOR_SPEC.validate_python(value, extra="ignore")
    return value


# A spec as read back from the integrations collection.
StoredConnectorSpec = Annotated[ConnectorSpec, BeforeValidator(_read_stored_spec)]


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
            methods=[_method_card(spec, method) for method in spec.auth],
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


def _method_card(spec: ConnectorSpec, method: AuthMethod) -> MethodCard:
    match method:
        case KeyAuth():
            return KeyMethodCard(
                fields=method.fields, token_url=method.token_url, host_field=method.host_field
            )
        case CliLoginAuth():
            # Only a CLI spec may offer a cli_login, so the else never runs.
            command = (
                spec.command if isinstance(spec, CliConnectorSpec) else ""  # pragma: no mutate
            )
            return CliLoginMethodCard(command=" ".join([command, *method.args]))


_SDK_INTERPRETERS = {SdkRuntime.PYTHON: "python3", SdkRuntime.NODE: "node"}
_SDK_SCRIPT_FLAGS = {SdkRuntime.PYTHON: "-c", SdkRuntime.NODE: "-e"}
_SDK_INTERPRETER_NAMES = frozenset({"python", "python3", "node", "nodejs"})


def sdk_interpreter(runtime: SdkRuntime) -> str:
    """Return the executable an SDK connector's script runs under."""
    return _SDK_INTERPRETERS[runtime]


def sdk_argv(runtime: SdkRuntime, args: Sequence[str]) -> tuple[str, ...]:
    """Return the interpreter's argv for an SDK call, however the drafter wrote the script's args.

    A leading interpreter name is dropped and a bare script gets the runtime's inline flag.
    """
    rest = list(args)
    if rest and rest[0] in _SDK_INTERPRETER_NAMES:
        rest = rest[1:]
    if rest and not rest[0].startswith("-"):
        rest = [_SDK_SCRIPT_FLAGS[runtime], *rest]
    return (sdk_interpreter(runtime), *rest)


def _install_lines(package: InstallPackage) -> list[str]:
    """Name the package as the card lists it; a script also shows every command it runs."""
    return [f"{package.name} {package.version}", *package.commands]


def _command_shape(spec: ConnectorSpec) -> str | None:
    if isinstance(spec, CliConnectorSpec):
        return f"{spec.command} ..."
    if isinstance(spec, SdkConnectorSpec):
        runtime = spec.sdk_runtime
        return f"{sdk_interpreter(runtime)} {_SDK_SCRIPT_FLAGS[runtime]} <script>"
    return None
