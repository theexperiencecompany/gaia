"""A REST connector's base URL: the one host its credential reaches, templated on the user's account or host."""

from collections.abc import Mapping
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.constants.connectors import HTTPS_PREFIX
from app.models.connector_auth import InvalidConnectorKeyError
from app.models.connector_auth_templates import FIELD_NAME_PATTERN, template_values

_WILDCARD = "*."
_DNS_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)
# A base_url host that is one {field} and nothing else: the user's own host.
_WHOLE_HOST_RE = re.compile(rf"^\{{({FIELD_NAME_PATTERN})\}}$")


def host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    """Say whether a host is listed; "*.x.com" covers subdomains only, as E2B's allowlist does."""
    return any(
        host.endswith(pattern.removeprefix("*"))
        if pattern.startswith(_WILDCARD)
        else host == pattern
        for pattern in allowed_hosts
    )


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
        if not value.startswith(HTTPS_PREFIX):
            raise ValueError("base_url must be https")
        host, _, path = value.removeprefix(HTTPS_PREFIX).partition("/")
        if _WHOLE_HOST_RE.fullmatch(host):
            if "{" in path:
                raise ValueError("base_url takes its {field} once, as its whole host")
            return value.rstrip("/")
        # The scheme holds no "." or "{", so it rides along in the first label harmlessly.
        first_label, _, rest = value.partition(".")
        braces = first_label.count("{")
        if "{" in rest or braces > 1 or braces != len(template_values(first_label)):
            raise ValueError("base_url takes one {field}, once, in its host's first label")
        return value.rstrip("/")

    @property
    def _host(self) -> str:
        return self.base_url.removeprefix(HTTPS_PREFIX).partition("/")[0]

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
