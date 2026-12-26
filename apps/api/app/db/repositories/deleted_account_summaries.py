"""Repository for deleted_account_summaries, and the reads that fill a summary before its account goes.

The reads span the tables of several domains, as the analytics ground truth does: they are one
question ("how did this account use GAIA"), asked once, in the transaction that erases the account.
"""

from datetime import datetime
from typing import NamedTuple, cast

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
    true,
    union_all,
)
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.account_deletion import USAGE_TREND_WINDOW, SummaryFeature
from app.constants.chat import ConversationSource
from app.constants.tasks import TaskAssignee
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.briefings import BriefingRow
from app.db.tables.content import FileRow, ShortLinkRow
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.tables.deleted_accounts import DeletedAccountSummaryRow
from app.db.tables.identity import UserOnboardingRow, UserRow
from app.db.tables.productivity import NoteRow
from app.db.tables.tasks import TaskRow
from app.db.tables.usage import LLMCallRow, UsageSnapshotRow
from app.models.conversation_log_models import EntryKind
from app.models.deleted_account_models import (
    AccountUsage,
    ChatDays,
    DeletedAccountSummary,
    DeletedAccountSummaryUpdate,
    FeatureUse,
    SharedAnswers,
)

#: date_trunc's unit and zone: a day is a UTC one, whatever the session's timezone.
_DAY = "day"
_UTC = "UTC"

_Owner = InstrumentedAttribute[str] | InstrumentedAttribute[str | None]


class _Rows(NamedTuple):
    """The rows that are one use each of a feature: their owner and creation columns, and which of a table's they are."""

    owner: _Owner
    created_at: InstrumentedAttribute[datetime]
    which: ColumnElement[bool] = true()


#: The features whose use is counted by its rows.
_FEATURE_ROWS: dict[SummaryFeature, _Rows] = {
    SummaryFeature.TODOS: _Rows(
        TaskRow.user_id,
        TaskRow.created_at,
        and_(TaskRow.assignee == TaskAssignee.USER.value, ~TaskRow.is_reminder),
    ),
    SummaryFeature.REMINDERS: _Rows(
        TaskRow.user_id, TaskRow.created_at, TaskRow.is_reminder.is_(True)
    ),
    SummaryFeature.WORKFLOWS: _Rows(
        TaskRow.user_id, TaskRow.created_at, TaskRow.assignee == TaskAssignee.GAIA.value
    ),
    SummaryFeature.BRIEFS: _Rows(BriefingRow.user_id, BriefingRow.created_at),
    SummaryFeature.NOTES: _Rows(NoteRow.user_id, NoteRow.created_at),
    SummaryFeature.FILES: _Rows(FileRow.user_id, FileRow.created_at),
    SummaryFeature.LINKS: _Rows(ShortLinkRow.user_id, ShortLinkRow.created_at),
}
#: A snapshot whose used count reached a feature's limit; a limit of 0 is a feature the plan lacks.
_AT_A_LIMIT = text(
    "EXISTS (SELECT 1 FROM jsonb_array_elements(usage_snapshots.features) AS feature"
    " WHERE (feature ->> 'limit')::int > 0"
    " AND (feature ->> 'used')::int >= (feature ->> 'limit')::int)"
)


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
        [row] = await self._rows(self._chat_days(sent, left_at))
        chat = ChatDays.model_validate(dict(row))
        spent = await self._scalars(
            select(func.sum(LLMCallRow.cost_usd)).where(LLMCallRow.user_id == user_id)
        )
        return AccountUsage(
            features=[
                FeatureUse(
                    feature=SummaryFeature.CHAT,
                    count=chat.sent,
                    first_at=chat.first_at,
                ),
                *[
                    FeatureUse.model_validate(dict(row))
                    for row in await self._rows(self._feature_counts(user_id))
                ],
            ],
            active_days=chat.days,
            recent_active_days=chat.recent_days,
            earlier_active_days=chat.earlier_days,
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
    def _chat_days(
        sent: ColumnElement[bool], left_at: datetime
    ) -> Select[tuple[int, datetime, int, int, int]]:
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
                    func.min(rows.created_at).label("first_at"),
                ).where(rows.owner == user_id, rows.which)
                for feature, rows in _FEATURE_ROWS.items()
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
