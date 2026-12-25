"""The link in a message that opens what waits for the user, on any phone, with no sign-in.

Whoever holds it can answer in the user's name, as they asked for, so it opens nothing else and
is over after a few days. Its token goes after the # of the address, which no server is sent.
"""

from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config.settings import settings
from app.constants.notifications import NEEDS_YOU_PATH, TASKS_PATH, LinkPurpose
from app.constants.tasks import ASK_LINK_LIFE
from app.models.tell_models import TellLink
from app.services.account_deletion.lock import is_being_deleted
from app.services.tasks.errors import ask_link_over
from app.utils.configured import configured

_SALT = "task-asks"


def _signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        configured(settings.SHARE_GRANT_SECRET, "SHARE_GRANT_SECRET"), salt=_SALT
    )


def ask_link(user_id: str) -> TellLink:
    """Return the link that opens what waits for a user now; where links can't be signed, their tasks page."""
    if settings.SHARE_GRANT_SECRET is None:
        return TellLink(purpose=LinkPurpose.OPEN_TASKS, url=f"{settings.FRONTEND_URL}{TASKS_PATH}")
    token = _signer().dumps(user_id)
    return TellLink(
        purpose=LinkPurpose.GO_THROUGH, url=f"{settings.FRONTEND_URL}{NEEDS_YOU_PATH}#{token}"
    )


async def asked_of(token: str) -> str:
    """Return whose link this is; raise once it is over, or was never one."""
    try:
        user_id = _signer().loads(token, max_age=int(ASK_LINK_LIFE.total_seconds()))
    except BadSignature as broken:
        raise ask_link_over() from broken
    if not isinstance(user_id, str) or await is_being_deleted(user_id):
        raise ask_link_over()
    return user_id
