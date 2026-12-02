"""Vault limits, grant scopes, placeholder suffixes and secret-request settings."""

from enum import StrEnum
from typing import Final

VAULT_ITEM_NAME_MAX_CHARS: Final = 80
VAULT_SECRET_MAX_CHARS: Final = 8192
VAULT_MAX_HOSTS: Final = 10
VAULT_MAX_ITEMS_PER_USER: Final = 500

#: A per-call consent (a sandbox env var, a note): "once:<approval id>", spent only by the call
#: that approval runs, and gone after the TTL.
ONCE_SCOPE_PREFIX: Final = "once:"
ONCE_GRANT_TTL_SECONDS: Final = 15 * 60

#: Placeholders a browser task writes for an item it was given as <alias>: <secret>alias</secret> is
#: the secret; these suffixes name its other parts. Browser-Use generates a TOTP code at fill time
#: for any placeholder ending in bu_2fa_code (browser_use/tools/registry/service.py).
USERNAME_PLACEHOLDER_SUFFIX: Final = "_username"
TOTP_PLACEHOLDER_SUFFIX: Final = "_bu_2fa_code"

SECRET_REQUEST_TTL_SECONDS: Final = 30 * 60
SECRET_REQUEST_KEY_PREFIX: Final = "secret_request:"
REQUEST_SECRET_TOOL: Final = "request_secret"
LIST_VAULT_ITEMS_TOOL: Final = "list_vault_items"


class VaultItemKind(StrEnum):
    LOGIN = "login"
    API_KEY = "api_key"
    NOTE = "note"


class SecretRequestKind(StrEnum):
    """What a secret request asks the user for: one page and one link serve all three."""

    VAULT_ITEM = "vault_item"
    CONNECTOR_KEY = "connector_key"
    MCP_TOKEN = "mcp_token"  # nosec B105 -- a kind name, not a token


class SecretRequestOutcome(StrEnum):
    """How a save on a secret request ended: saved, or refused with copy for a retry."""

    SAVED = "saved"
    ERROR = "error"


class VaultUseKind(StrEnum):
    """Where a resolved item goes: typed into a page, or set as an env var in the sandbox."""

    BROWSER = "browser"
    SANDBOX = "sandbox"
