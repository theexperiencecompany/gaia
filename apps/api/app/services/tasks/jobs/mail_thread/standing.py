"""Whose the reply draft on a followed thread is now."""

from enum import StrEnum

from app.models.mail_thread_models import MailThread
from app.services.mail.thread_reader import ThreadHead


class DraftStanding(StrEnum):
    """Whose the draft on a thread is, so nobody's words are ever overwritten."""

    #: No draft, and nothing against writing one.
    NONE = "none"
    #: GAIA saved it and nobody has touched it since.
    OURS = "ours"
    #: The user wrote it, or changed GAIA's: it is theirs.
    THEIRS = "theirs"
    #: The user threw GAIA's away and nothing new came since: they want none for this message.
    TURNED_DOWN = "turned_down"


def draft_standing(kept: MailThread | None, head: ThreadHead) -> DraftStanding:
    """Tell whose the draft on the thread is, by the message id Gmail changes on every edit.

    One a broken-off run saved before it could note it reads as the user's: it stays, and no
    second one is written.
    """
    ours = kept.draft if kept is not None else None
    if head.draft_message_id is not None:
        is_ours = ours is not None and ours.draft_message_id == head.draft_message_id
        return DraftStanding.OURS if is_ours else DraftStanding.THEIRS
    is_last_word = head.newest is not None and ours is not None and ours.draft_for == head.newest.id
    return DraftStanding.TURNED_DOWN if is_last_word else DraftStanding.NONE
