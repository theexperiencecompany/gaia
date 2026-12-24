"""Repository for deleted_account_summaries, and the reads that fill a summary before its account goes.

The reads span the tables of several domains, as the analytics ground truth does: they are one
question ("how did this account use GAIA"), asked once, in the transaction that erases the account.
"""

from datetime import datetime
from typing import cast

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    cast as sql_cast,
    distinct,
    exists,
    func,
    literal,
    select,
    text,
    union_all,
)
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.account_deletion import USAGE_TREND_WINDOW, SummaryFeature
from app.constants.chat import ConversationSource
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.account_deletions import DeletedAccountSummaryRow
from app.db.tables.automation import WorkflowRow
from app.db.tables.briefings import BriefingRow
from app.db.tables.content import FileRow, ShortLinkRow
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.tables.identity import UserOnboardingRow, UserRow
from app.db.tables.productivity import NoteRow, ReminderRow, TodoRow
from app.db.tables.usage import LLMCallRow, UsageSnapshotRow
from app.models.account_deletion_models import (
    AccountUsage,
    DeletedAccountSummary,
    DeletedAccountSummaryUpdate,
    FeatureUse,
    SharedAnswers,
)
from app.models.conversation_log_models import EntryKind

#: date_trunc's unit and zone: a day is a UTC one, whatever the session's timezone.
_DAY = "day"
_UTC = "UTC"

_Owner = InstrumentedAttribute[str] | InstrumentedAttribute[str | None]

#: The features whose use is one table's rows, with the table's owner and creation columns.
_FEATURE_TABLES: dict[SummaryFeature, tuple[_Owner, InstrumentedAttribute[datetime]]] = {
    SummaryFeature.TODOS: (TodoRow.user_id, TodoRow.created_at),
    SummaryFeature.REMINDERS: (ReminderRow.user_id, ReminderRow.created_at),
    SummaryFeature.WORKFLOWS: (WorkflowRow.user_id, WorkflowRow.created_at),
    SummaryFeature.BRIEFS: (BriefingRow.user_id, BriefingRow.created_at),
    SummaryFeature.NOTES: (NoteRow.user_id, NoteRow.created_at),
    SummaryFeature.FILES: (FileRow.user_id, FileRow.created_at),
    SummaryFeature.LINKS: (ShortLinkRow.user_id, ShortLinkRow.created_at),
}
#: A snapshot whose used count reached a feature's limit; a limit of 0 is a feature the plan lacks.
_AT_A_LIMIT = text(
    "EXISTS (SELECT 1 FROM jsonb_array_elements(usage_snapshots.features) AS feature"
    " WHERE (feature ->> 'limit')::int > 0"
    " AND (feature ->> 'used')::int >= (feature ->> 'limit')::int)"
)


def _number(value: object) -> int:
    return int(str(value or 0))


class DeletedAccountSummariesRepository(
    PostgresRepository[DeletedAccountSummary, DeletedAccountSummaryUpdate]
):
    table = DeletedAccountSummaryRow
    document_model = DeletedAccountSummary
    update_model = DeletedAccountSummaryUpdate
    uses_object_id = False

    async def usage_of(self, user_id: str, left_at: datetime) -> AccountUsage:
        """Read how the account used GAIA up to left_at."""
        sent = and_(
            ConversationEntryRow.user_id == user_id,
            ConversationEntryRow.kind == EntryKind.USER_MESSAGE.value,
        )
        chat = (await self._rows(self._chat_days(sent, left_at)))[0]
        spent = await self._scalars(
            select(func.sum(LLMCallRow.cost_usd)).where(LLMCallRow.user_id == user_id)
        )
        return AccountUsage(
            features=[
                FeatureUse(
                    feature=SummaryFeature.CHAT,
                    count=_number(chat["sent"]),
                    first_at=chat["first_at"],
                ),
                *[
                    FeatureUse.model_validate(dict(row))
                    for row in await self._rows(self._feature_counts(user_id))
                ],
            ],
            active_days=_number(chat["days"]),
            recent_active_days=_number(chat["recent_days"]),
            earlier_active_days=_number(chat["earlier_days"]),
            surfaces=await self._surfaces(user_id),
            hit_limit=await self._true(
                exists().where(UsageSnapshotRow.user_id == user_id, _AT_A_LIMIT)
            ),
            ai_cost_usd=float(str(spent[0] or 0)),
        )

    async def accounts_sharing(
        self, *, profession: str | None, region: str, heard_from: str | None
    ) -> SharedAnswers:
        """Count the live accounts giving each answer: the crowd a summary's answer hides in."""
        area = func.lower(func.split_part(UserRow.timezone, "/", 1))
        rows = await self._rows(
            select(
                func.count()
                .filter(func.lower(UserOnboardingRow.profession) == profession)
                .label("profession"),
                func.count().filter(area == region).label("region"),
                func.count().filter(UserOnboardingRow.heard_from == heard_from).label("heard_from"),
            )
            .select_from(UserRow)
            .outerjoin(UserOnboardingRow)
        )
        return SharedAnswers.model_validate(dict(rows[0]))

    @staticmethod
    def _chat_days(sent: ColumnElement[bool], left_at: datetime) -> Select[tuple[object, ...]]:
        """Count the messages and the days with one: ever, in the last window, and in the one before it."""
        day = func.date_trunc(_DAY, ConversationEntryRow.at, _UTC)
        recent_from = left_at - USAGE_TREND_WINDOW
        earlier_from = recent_from - USAGE_TREND_WINDOW
        return select(
            func.count().label("sent"),
            func.min(ConversationEntryRow.at).label("first_at"),
            func.count(distinct(day)).label("days"),
            func.count(distinct(day))
            .filter(ConversationEntryRow.at >= recent_from)
            .label("recent_days"),
            func.count(distinct(day))
            .filter(ConversationEntryRow.at >= earlier_from, ConversationEntryRow.at < recent_from)
            .label("earlier_days"),
        ).where(sent)

    @staticmethod
    def _feature_counts(user_id: str) -> Select[tuple[object, ...]]:
        counts = union_all(
            *(
                select(
                    sql_cast(literal(feature.value), String).label("feature"),
                    func.count().label("count"),
                    func.min(created_at).label("first_at"),
                ).where(owner == user_id)
                for feature, (owner, created_at) in _FEATURE_TABLES.items()
            )
        ).subquery()
        return cast("Select[tuple[object, ...]]", select(counts))

    async def _surfaces(self, user_id: str) -> list[ConversationSource]:
        """Return the apps the person talked to GAIA in; its own background chats are not one."""
        spoken = await self._scalars(
            select(ConversationRow.source).where(ConversationRow.user_id == user_id).distinct()
        )
        background = {ConversationSource.WORKFLOW_SYSTEM, ConversationSource.BACKGROUND}
        return sorted({ConversationSource(str(source)) for source in spoken} - background)

    async def _true(self, condition: ColumnElement[bool]) -> bool:
        return bool((await self._scalars(select(condition)))[0])


deleted_account_summary_repository = DeletedAccountSummariesRepository()
