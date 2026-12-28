"""A connector: any CLI, REST API or SDK GAIA runs with the user's credential, described as data.

CLI, REST and SDK are the three shapes of one spec, told apart by kind. Each call runs in a fresh runner that
holds the credential for that one call (see app/services/connectors/). How the user connects is the spec's
auth methods (see app/models/connector_auth.py); what the card shows is app/models/connector_cards.py.
"""

from collections.abc import Mapping
from enum import StrEnum
import hashlib
import json
import re
from typing import Annotated, Literal, Self, override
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
from pydantic.main import IncEx
import regex

from app.constants.connectors import (
    CONNECTOR_GUIDANCE_MAX_CHARS,
    MAX_AUTH_METHODS,
    MAX_CONNECTOR_ACTIONS,
    MAX_CONNECTOR_HOSTS,
    MAX_CONNECTOR_PACKAGES,
)
from app.models.connector_auth import (
    HOSTNAME_PATTERN,
    AuthMethod,
    CliLoginAuth,
    FieldInput,
    InvalidConnectorKeyError,
    KeyAuth,
    bare_host,
)
from app.models.connector_credentials import ConnectorCredential, KeyCredential
from app.models.connector_packages import CpuArch, InstallPackage
from app.models.connector_rest_config import RestConfig, host_allowed
from app.models.connector_sdk import SdkRuntime

_HOST_RE = re.compile(rf"^(\*\.)?{HOSTNAME_PATTERN}$")
_COMMAND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# Stands in for an account's value when a host template is checked against allowed_hosts.
_SAMPLE_ACCOUNT = "account"
# Fields only the connect card reads. Capability and usage steer the model on every later run,
# so changing them needs the user's yes on the card, as a change of reach does.
_CARD_ONLY_FIELD_KEYS: IncEx = {"label", "placeholder"}
_CARD_ONLY_METHOD_KEYS: dict[str, IncEx | bool] = {
    "token_url": True,  # nosec B105 -- excludes a field from a dump, holds no value
    "fields": {"__all__": _CARD_ONLY_FIELD_KEYS},
}
# actions only names calls for the sidebar: the gate reads the call itself, never a label.
_COSMETIC_FIELDS: dict[str, IncEx | bool] = {
    "auth": {"__all__": _CARD_ONLY_METHOD_KEYS},
    "actions": True,
}


# A key is what the user typed, by field; a login is the files its CLI wrote.
_REACH_FIELDS: dict[str, IncEx | bool] = {
    "kind": True,
    "provider_domain": True,
    "allowed_hosts": True,
    "auth": {
        "__all__": {
            "kind": True,
            "host_field": True,
            "captures": True,
            "fields": {"__all__": {"name": True, "input": True}},
        }
    },
}


def _fingerprint(dumped: dict[str, object]) -> str:
    # Sorted: jsonb hands a stored spec back with its keys in another order.
    return hashlib.sha256(json.dumps(dumped, sort_keys=True).encode()).hexdigest()


class ConnectorKind(StrEnum):
    CLI = "cli"
    REST = "rest"
    SDK = "sdk"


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


class ConnectorAction(BaseModel):
    """One thing a user can have GAIA do here, in their words, and the call that does it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(
        min_length=2,
        max_length=40,
        description='Plain words, no command or path: "Pull requests" for a read, "Send an email" for a change',
    )
    call: str = Field(
        min_length=1,
        max_length=200,
        description='What runs: "pr list", "POST /emails", or the SDK function',
    )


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
    actions: list[ConnectorAction] = Field(
        min_length=1,
        max_length=MAX_CONNECTOR_ACTIONS,
        description="The main things it can do, as the user sees them listed",
    )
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
        return _fingerprint(self.model_dump(exclude=_COSMETIC_FIELDS))

    def reach_fingerprint(self) -> str:
        """Hash where the credential goes and what the user gave to sign in, never the tool or its version.

        What a connect to a connector GAIA ships covers: GAIA proves its own updates, so a newer CLI
        asks nobody to reconnect, while a new host or another field to fill in still does.
        """
        return _fingerprint(self.model_dump(include=_REACH_FIELDS))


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

    @override
    def _host_values(self) -> set[str]:
        return {name for name in (self.rest.account_value, self.rest.host_value) if name}

    def base_url(self, values: Mapping[str, str]) -> str:
        """Return the base URL a call goes to with these values: the user's own host, else one in allowed_hosts."""
        if (name := self.rest.host_value) is not None:
            # Define time made this the key method's host_field, so its value is the user's host.
            return self.rest.base_url_for({name: bare_host(values[name])})
        url = self.rest.base_url_for(values)
        host = urlsplit(url).hostname
        if host is None or not host_allowed(host, self.allowed_hosts):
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
