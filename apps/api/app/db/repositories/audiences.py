"""Repository for the audiences table, and the one place a rule becomes SQL."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, and_, exists, func, not_, select

from app.constants.broadcasts import LONG_UNSEEN, AudiencePlan
from app.constants.email import EmailTopic
from app.db.repositories.postgres_base import ASCENDING, PostgresRepository
from app.db.tables.account_deletions import AccountDeletionRow
from app.db.tables.billing import SubscriptionRow
from app.db.tables.broadcasts import AudienceRow
from app.db.tables.identity import UserPlatformLinkRow, UserRow
from app.db.user_predicates import seen_between, takes_topic
from app.models.broadcast_models import (
    AudienceCount,
    AudienceDocument,
    AudienceRule,
    AudienceUpdate,
)
from app.models.payment_models import NEVER_CHARGED, SubscriptionStatus


def in_audience(rule: AudienceRule, now: datetime) -> ColumnElement[bool]:
    """Match everyone a rule describes, wanting news or not; an account being deleted is in none."""
    leaving = exists().where(AccountDeletionRow.user_id == UserRow.id)
    parts: list[ColumnElement[bool]] = [not_(leaving)]
    if rule.plan is not None:
        parts.append(_on_plan(rule.plan))
    if rule.used_within_days is not None:
        parts.append(seen_between(now - timedelta(days=rule.used_within_days), None))
    if rule.unused_for_days is not None:
        parts.append(seen_between(None, now - timedelta(days=rule.unused_for_days)))
    if rule.joined_within_days is not None:
        parts.append(UserRow.created_at > now - timedelta(days=rule.joined_within_days))
    if rule.chat_app is not None:
        parts.append(
            exists().where(
                UserPlatformLinkRow.user_id == UserRow.id,
                UserPlatformLinkRow.platform == rule.chat_app.value,
            )
        )
    return and_(*parts)


def _on_plan(plan: AudiencePlan) -> ColumnElement[bool]:
    def has(*status: ColumnElement[bool]) -> ColumnElement[bool]:
        return exists().where(SubscriptionRow.user_id == UserRow.id, *status)

    paying = has(SubscriptionRow.status == SubscriptionStatus.ACTIVE.value)
    charged = has(SubscriptionRow.status.not_in([status.value for status in NEVER_CHARGED]))
    match plan:
        case AudiencePlan.PAYING:
            return paying
        case AudiencePlan.LAPSED:
            return and_(charged, not_(paying))
        case AudiencePlan.NEVER_PAID:
            return not_(charged)


class AudienceRepository(PostgresRepository[AudienceDocument, AudienceUpdate]):
    table = AudienceRow
    document_model = AudienceDocument
    update_model = AudienceUpdate
    uses_object_id = True

    async def list_by_name(self) -> list[AudienceDocument]:
        return await self._find(sort=[("name", ASCENDING)])

    async def count_people(self, rule: AudienceRule) -> AudienceCount:
        """Count who a rule reaches now, in one pass over users."""
        now = datetime.now(UTC)
        wants, unseen = takes_topic(EmailTopic.NEWS), seen_between(None, now - LONG_UNSEEN)
        [row] = await self._rows(
            select(
                func.count().filter(wants).label("people"),
                func.count().filter(not_(wants)).label("turned_off"),
                func.count().filter(wants, unseen).label("long_unseen"),
            )
            .select_from(UserRow)
            .where(in_audience(rule, now))
        )
        return AudienceCount.model_validate(dict(row))


audience_repository = AudienceRepository()
