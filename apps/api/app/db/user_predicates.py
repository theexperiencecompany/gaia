"""Questions about a person that more than one query asks: were they around, do they want email."""

from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, not_, or_
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.email import EmailTopic
from app.constants.notifications import NotificationChannel
from app.db.tables.identity import UserRow
from app.db.typed_sql import typed_sql


def last_seen() -> ColumnElement[datetime]:
    """When someone last used GAIA, or joined if they never have."""
    return typed_sql(func.coalesce(UserRow.last_active_at, UserRow.created_at))


def seen_between(after: datetime | None, until: datetime | None) -> ColumnElement[bool]:
    """Match who was last_seen in (after, until], open at a None, in terms the activity index serves."""

    def within(
        column: InstrumentedAttribute[datetime] | InstrumentedAttribute[datetime | None],
    ) -> ColumnElement[bool]:
        bounds: list[ColumnElement[bool]] = []
        if after is not None:
            bounds.append(column > after)
        if until is not None:
            bounds.append(column <= until)
        return and_(*bounds)

    return or_(
        within(UserRow.last_active_at),
        and_(UserRow.last_active_at.is_(None), within(UserRow.created_at)),
    )


def takes_email() -> ColumnElement[bool]:
    """Match who has not turned email off."""
    off = UserRow.notification_channel_prefs.contains({NotificationChannel.EMAIL.value: False})
    return or_(UserRow.notification_channel_prefs.is_(None), not_(off))


def takes_topic(topic: EmailTopic) -> ColumnElement[bool]:
    """Match who wants_email(user, topic) is true of; a contract test keeps the two equal."""
    off = UserRow.email_topic_prefs.contains({topic.value: False})
    return and_(takes_email(), or_(UserRow.email_topic_prefs.is_(None), not_(off)))
