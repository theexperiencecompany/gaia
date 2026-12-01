"""Seal a value under its owner's data key, and open one with an audit record: for MCP credential rows, vault items, saved browser logins and instance provider configs."""

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.services.envelope.cipher import (
    INSTANCE_ACTOR,
    INSTANCE_OWNER,
    BrowserStateCell,
    CredentialCell,
    CredentialPurpose,
    CredentialUnreadableError,
    Opened,
    ProviderCredentialCell,
    SealedCell,
    UnreadableReason,
    is_sealed,
)
from app.services.envelope.data_keys import data_key
from app.services.envelope.kek import settings_key_ring
from app.services.envelope.legacy import (
    browser_fernet,
    open_fernet,
    open_legacy,
    provider_fernet,
)
from app.services.runtime.secrets_store import get_instance_secret
from shared.py.wide_events import log

# One message per opened credential, so the audit trail is one query: outcome names the result.
CREDENTIAL_OPENED_AUDIT = "stored credential opened"
CREDENTIAL_OPENED_OK = "ok"


async def seal(cell: SealedCell, plaintext: str) -> str:
    """Seal plaintext to its cell under the owner's data key."""
    return (await data_key(cell.user_id)).seal(cell, plaintext)


async def _open(cell: SealedCell, stored: str) -> Opened:
    if is_sealed(stored):
        return (await data_key(cell.user_id)).open(cell, stored)
    match cell:
        case CredentialCell():
            return open_legacy(settings_key_ring(), cell, stored)
        case ProviderCredentialCell():
            return open_fernet(provider_fernet(await get_instance_secret()), cell, stored)
        case BrowserStateCell():
            browser_key: str | None = settings.BROWSER_STATE_ENCRYPTION_KEY
            return open_fernet(browser_fernet(cell, browser_key), cell, stored)
        case _:
            raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED)


async def audited_open(
    cell: SealedCell, stored: str, purpose: CredentialPurpose, **context: str
) -> str:
    """Open a stored value and audit the read (who, what, why, plus context); an unreadable one raises."""
    fields = {**cell.audit_fields(), **context}
    actor = INSTANCE_ACTOR if cell.user_id == INSTANCE_OWNER else cell.user_id
    try:
        opened = await _open(cell, stored)
    except CredentialUnreadableError as e:
        log.audit(
            CREDENTIAL_OPENED_AUDIT,
            actor=actor,
            purpose=purpose,
            outcome=e.reason,
            **fields,
        )
        log.error(
            f"{LogTag.MCP} Stored credential did not open",
            reason=e.reason,
            error_type=type(e).__name__,
            **fields,
        )
        raise
    log.audit(
        CREDENTIAL_OPENED_AUDIT,
        actor=actor,
        purpose=purpose,
        outcome=CREDENTIAL_OPENED_OK,
        format=opened.format,
        key_id=opened.key_id,
        **fields,
    )
    return opened.plaintext
