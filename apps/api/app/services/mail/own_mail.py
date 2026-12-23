"""Which mail in a user's inbox GAIA sent itself: briefs, notices, support and founder mail.

Every email this deployment sends is stamped. A stamp alone proves nothing, since anyone can add a
header, so it counts only on mail from an address this deployment sends from.
"""

from collections.abc import Iterable
from email.utils import parseaddr

from app.config.settings import settings
from app.constants.email import FOUNDER_SENDER, GAIA_MAIL_HEADER, SUPPORT_EMAIL
from app.models.composio_schemas.gmail import GmailHeader


def mailbox(address: str) -> str:
    """Return the bare address, casefolded; empty when there is none."""
    return parseaddr(address)[1].casefold()


def sent_by_gaia(sender: str, headers: Iterable[GmailHeader]) -> bool:
    """Whether GAIA itself sent a message.

    Its brief and support mailboxes send nothing else, so their address is enough. A person also
    writes from the founder's, so mail from there needs the stamp.
    """
    address = mailbox(sender)
    if address in {mailbox(settings.EMAIL_FROM), SUPPORT_EMAIL}:
        return True
    return address == mailbox(FOUNDER_SENDER) and any(
        header.name.casefold() == GAIA_MAIL_HEADER.casefold() for header in headers
    )
