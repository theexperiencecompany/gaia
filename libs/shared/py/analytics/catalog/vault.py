"""Vault events: items saved, used, deleted and asked for. Kinds and places, never names, hosts or values."""

from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent

__all__ = [
    "VaultGrantRevoked",
    "VaultItemDeleted",
    "VaultItemSaved",
    "VaultSecretRequested",
    "VaultSaveVia",
    "VaultSecretUsed",
]

VaultKind = Literal["login", "api_key", "note"]
VaultSaveVia = Literal["settings", "secret_request"]


class VaultItemSaved(ServerEvent):
    """The user saved a vault item: a new one, or new values for one they had."""

    event: ClassVar[str] = "vault:item_saved"
    budget_per_user_day: ClassVar[int] = 100

    kind: VaultKind
    via: VaultSaveVia
    replaced: bool


class VaultItemDeleted(ServerEvent):
    """The user deleted a vault item."""

    event: ClassVar[str] = "vault:item_deleted"
    budget_per_user_day: ClassVar[int] = 100

    kind: VaultKind


class VaultGrantRevoked(ServerEvent):
    """The user took back a place a vault item may be used without asking."""

    event: ClassVar[str] = "vault:grant_revoked"
    budget_per_user_day: ClassVar[int] = 100

    kind: VaultKind


class VaultSecretRequested(ServerEvent):
    """GAIA asked the user to enter a secret, on a card or through a link."""

    event: ClassVar[str] = "vault:secret_requested"
    budget_per_user_day: ClassVar[int] = 50

    kind: Literal["vault_item", "connector_key", "mcp_token"]
    by_link: bool


class VaultSecretUsed(ServerEvent):
    """A vault item was opened at its point of use: typed into a page, or set in the sandbox."""

    event: ClassVar[str] = "vault:secret_used"
    budget_per_user_day: ClassVar[int] = 500

    kind: VaultKind
    use: Literal["browser", "sandbox"]
