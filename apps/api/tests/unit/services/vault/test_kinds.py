"""Each kind's form, as the API serves it to every surface: its fields in order, which a new item must fill, and which hold a value."""

import pytest

from app.models.connector_auth import FieldInput
from app.models.vault_db_models import VaultItemKind
from app.services.vault.kinds import kind_specs, value_fields

_Field = tuple[str, str, FieldInput, str | None, bool, bool]


def _form(kind: VaultItemKind) -> tuple[str, list[_Field]]:
    [spec] = [spec for spec in kind_specs() if spec.kind is kind]
    return spec.label, [
        (f.field.name, f.field.label, f.field.input, f.field.placeholder, f.required, f.holds_value)
        for f in spec.fields
    ]


_NAME: _Field = ("name", "Name", FieldInput.TEXT, "GitHub", True, False)
_TOTP: _Field = (
    "totp_seed",
    "2FA setup key (optional)",
    FieldInput.SECRET,
    "JBSW Y3DP EHPK 3PXP",
    False,
    True,
)


@pytest.mark.parametrize(
    ("kind", "label", "fields"),
    [
        (
            VaultItemKind.LOGIN,
            "Login",
            [
                _NAME,
                ("site", "Site", FieldInput.TEXT, "github.com", True, False),
                ("username", "Username or email", FieldInput.TEXT, "you@example.com", False, True),
                ("secret", "Password", FieldInput.SECRET, None, True, True),
                _TOTP,
            ],
        ),
        (
            VaultItemKind.API_KEY,
            "API key",
            [
                _NAME,
                (
                    "site",
                    "Only for this site (optional)",
                    FieldInput.TEXT,
                    "api.openai.com",
                    False,
                    False,
                ),
                ("secret", "API key", FieldInput.SECRET, None, True, True),
            ],
        ),
        (
            VaultItemKind.NOTE,
            "Note",
            [_NAME, ("secret", "Note", FieldInput.FILE, None, True, True)],
        ),
    ],
    ids=str,
)
def test_each_kind_serves_its_own_form(
    kind: VaultItemKind, label: str, fields: list[_Field]
) -> None:
    assert _form(kind) == (label, fields)


def test_every_kind_has_a_form_in_the_order_the_kinds_are_declared() -> None:
    assert [spec.kind for spec in kind_specs()] == list(VaultItemKind)


def test_a_request_asks_for_the_2fa_key_only_when_the_agent_wants_one() -> None:
    names = [form.field.name for form in value_fields(VaultItemKind.LOGIN, with_totp=False)]

    assert names == ["username", "secret"]
