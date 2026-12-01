"""What each kind of vault item holds: the one table the API checks items against and every form is built from."""

from dataclasses import dataclass
from enum import StrEnum

from app.models.connector_auth import CredentialField, FieldInput
from app.models.vault_db_models import VaultItemKind
from app.schemas.vault import VaultFormField, VaultKindSpec
from app.services.envelope.cipher import VaultField

NAME_FIELD = "name"
SITE_FIELD = "site"


class SiteRule(StrEnum):
    """Whether a kind is bound to a site."""

    REQUIRED = "required"
    OPTIONAL = "optional"
    NONE = "none"


@dataclass(frozen=True)
class KindRules:
    """One kind's parts: its site rule, whether it holds a username and a 2FA key, and its labels."""

    label: str
    value_label: str
    value_input: FieldInput
    site: SiteRule
    site_label: str
    site_placeholder: str
    has_username: bool
    has_totp: bool
    misfit: str


VAULT_KIND_RULES: dict[VaultItemKind, KindRules] = {
    VaultItemKind.LOGIN: KindRules(
        label="Login",
        value_label="Password",
        value_input=FieldInput.SECRET,
        site=SiteRule.REQUIRED,
        site_label="Site",
        site_placeholder="github.com",
        has_username=True,
        has_totp=True,
        misfit="A login needs the site it signs in to.",
    ),
    VaultItemKind.API_KEY: KindRules(
        label="API key",
        value_label="API key",
        value_input=FieldInput.SECRET,
        site=SiteRule.OPTIONAL,
        site_label="Only for this site (optional)",
        site_placeholder="api.openai.com",
        has_username=False,
        has_totp=False,
        misfit="An API key has no username or 2FA code.",
    ),
    VaultItemKind.NOTE: KindRules(
        label="Note",
        value_label="Note",
        value_input=FieldInput.FILE,
        site=SiteRule.NONE,
        site_label="Site",
        site_placeholder="",
        has_username=False,
        has_totp=False,
        misfit="A note has no site, username or 2FA code.",
    ),
}


def value_fields(kind: VaultItemKind, *, with_totp: bool) -> list[VaultFormField]:
    """Return the fields that hold a kind's values, in order: username, the secret, its 2FA key when asked."""
    rules = VAULT_KIND_RULES[kind]
    fields: list[VaultFormField] = []
    if rules.has_username:
        fields.append(
            VaultFormField(
                field=CredentialField(
                    name=VaultField.USERNAME,
                    label="Username or email",
                    input=FieldInput.TEXT,
                    placeholder="you@example.com",
                ),
                required=False,
                holds_value=True,
            )
        )
    fields.append(
        VaultFormField(
            field=CredentialField(
                name=VaultField.SECRET, label=rules.value_label, input=rules.value_input
            ),
            required=True,
            holds_value=True,
        )
    )
    if rules.has_totp and with_totp:
        fields.append(
            VaultFormField(
                field=CredentialField(
                    name=VaultField.TOTP_SEED,
                    label="2FA setup key (optional)",
                    placeholder="JBSW Y3DP EHPK 3PXP",
                ),
                required=False,
                holds_value=True,
            )
        )
    return fields


def _spec(kind: VaultItemKind) -> VaultKindSpec:
    rules = VAULT_KIND_RULES[kind]
    fields = [
        VaultFormField(
            field=CredentialField(
                name=NAME_FIELD, label="Name", input=FieldInput.TEXT, placeholder="GitHub"
            ),
            required=True,
            holds_value=False,
        )
    ]
    if rules.site is not SiteRule.NONE:
        fields.append(
            VaultFormField(
                field=CredentialField(
                    name=SITE_FIELD,
                    label=rules.site_label,
                    input=FieldInput.TEXT,
                    placeholder=rules.site_placeholder,
                ),
                required=rules.site is SiteRule.REQUIRED,
                holds_value=False,
            )
        )
    return VaultKindSpec(
        kind=kind,
        label=rules.label,
        fields=[*fields, *value_fields(kind, with_totp=True)],
    )


def kind_specs() -> list[VaultKindSpec]:
    """Return every kind's form, in the order the kinds are declared."""
    return [_spec(kind) for kind in VaultItemKind]
