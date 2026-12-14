"""NotificationRepository on real Postgres: a notification row, its request columns and its channel rows.

The notification is addressed by its uuid; each channel's send is claimed once by the
notification_channels primary key; the request a notification was sent from reads back exactly
as it was stored, brief cards included.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.briefing_factories import make_briefing_payload
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.briefing import BriefingKind, EditionFamily
from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.db.repositories.errors import RepositoryError
from app.db.repositories.notifications import NotificationRepository
from app.db.repositories.users import user_repository
from app.models.brief_document_models import BriefingModel, EditionRender
from app.models.brief_view_models import BriefEditionNotification, BriefNoteNotification
from app.models.notification.details_models import (
    ApprovalNotification,
    NotificationDetails,
    QuestionNotification,
    ReminderNotification,
    TodoFailedNotification,
    TodoNotification,
    WorkflowCompletedNotification,
    WorkflowFailedNotification,
)
from app.models.notification.notification_models import (
    ActionConfig,
    ActionType,
    ChannelConfig,
    ChannelDeliveryStatus,
    NotificationAction,
    NotificationContent,
    NotificationListFilters,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
    NotificationUpdate,
    RedirectConfig,
)
from app.services.briefing.editions import DAILY_FAMILY_WEIGHTS
from app.services.briefing.view import briefing_card
from app.services.notification import orchestrator as orchestrator_module
from app.services.notification.orchestrator import NotificationOrchestrator

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
CONVERSATION_ID = "conv-1"
CREATED = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser, pg_engine: AsyncEngine) -> NotificationRepository:
    for user in (USER, OTHER):
        await make_user(user)
    await ensure_postgres_conversation(pg_engine, CONVERSATION_ID, USER)
    return NotificationRepository()


def _request(notification_id: str, user_id: str = USER, **overrides: object) -> NotificationRequest:
    fields: dict[str, object] = {
        "id": notification_id,
        "user_id": user_id,
        "source": NotificationSourceEnum.AI_AGENT,
        "content": NotificationContent(title="t", body="b"),
        "created_at": CREATED,
    }
    fields.update(overrides)
    return NotificationRequest.model_validate(fields)


def _record(
    notification_id: str = "n1", user_id: str = USER, **overrides: object
) -> NotificationRecord:
    created_at = overrides.pop("created_at", CREATED)
    fields: dict[str, object] = {
        "id": notification_id,
        "user_id": user_id,
        "created_at": created_at,
        "original_request": _request(notification_id, user_id, created_at=created_at),
    }
    fields.update(overrides)
    return NotificationRecord.model_validate(fields)


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        return [tuple(row) for row in (await connection.execute(text(sql))).fetchall()]


class TestStorage:
    async def test_a_notification_reads_back_by_its_uuid_with_its_whole_request(self, repo):
        request = _request(
            "uuid-1",
            type=NotificationType.WARNING,
            priority=1,
            channels=[ChannelConfig(channel_type="telegram", priority=2)],
            message_class=ProactiveMessageClass.USER_TIMED,
            conversation_id=CONVERSATION_ID,
            message="Your todo finished.",
        )
        stored = await repo.create(_record("uuid-1", original_request=request))

        fetched = await repo.get_for_user("uuid-1", USER)

        assert fetched == stored
        assert fetched is not None and fetched.original_request == request
        assert await repo.get_for_user("uuid-1", OTHER) is None
        assert await repo.get_for_user("uuid-1", None) == stored

    async def test_the_row_is_keyed_by_its_notification_id_alone(self, repo, pg_engine):
        await repo.create(_record("uuid-1"))

        [(notification_id, details)] = await _rows(
            pg_engine, "SELECT notification_id, request_details FROM notifications"
        )

        assert notification_id == "uuid-1"
        assert details is None

    async def test_insert_if_absent_stores_a_notification_once(self, repo):
        assert await repo.insert_if_absent(_record("once")) is True
        assert await repo.insert_if_absent(_record("once", status=NotificationStatus.READ)) is False

        stored = await repo.get_for_user("once", USER)
        assert stored is not None and stored.status == NotificationStatus.PENDING

    async def test_a_channel_is_claimed_once_and_its_outcome_replaces_the_claim(self, repo):
        await repo.insert_if_absent(_record("claimed"))
        delivered_at = datetime(2026, 11, 30, 9, 1, tzinfo=UTC)

        assert await repo.claim_channel("claimed", "telegram") is True
        assert await repo.claim_channel("claimed", "telegram") is False
        assert await repo.claim_channel("claimed", "push") is True
        await repo.record_channel(
            "claimed",
            ChannelDeliveryStatus(
                channel_type="telegram",
                status=NotificationStatus.DELIVERED,
                delivered_at=delivered_at,
            ),
        )

        stored = await repo.get_for_user("claimed", USER)
        assert stored is not None
        assert stored.channels == [
            ChannelDeliveryStatus(channel_type="push", status=NotificationStatus.PENDING),
            ChannelDeliveryStatus(
                channel_type="telegram",
                status=NotificationStatus.DELIVERED,
                delivered_at=delivered_at,
            ),
        ]

    async def test_created_channels_are_stored_as_rows(self, repo, pg_engine):
        await repo.create(
            _record(
                "with-channels",
                channels=[
                    ChannelDeliveryStatus(
                        channel_type="email", status=NotificationStatus.FAILED, error_message="x"
                    )
                ],
            )
        )

        assert await _rows(
            pg_engine,
            "SELECT notification_id, channel_type, status, error_message FROM notification_channels",
        ) == [("with-channels", "email", "failed", "x")]

    async def test_a_channels_error_and_skip_flag_read_back(self, repo):
        channels = [
            ChannelDeliveryStatus(
                channel_type="email",
                status=NotificationStatus.FAILED,
                error_message="bounced",
                skipped=True,
            )
        ]

        await repo.create(_record("flags", channels=channels))

        stored = await repo.get_for_user("flags", USER)
        assert stored is not None and stored.channels == channels

    async def test_a_notification_that_vanishes_inside_its_own_insert_is_an_error(
        self, repo, monkeypatch
    ):
        monkeypatch.setattr(repo, "_fetch", AsyncMock(return_value=None))

        with pytest.raises(RepositoryError, match="notification gone vanished"):
            await repo.create(_record("gone"))

    async def test_insert_if_absent_stores_the_channels_with_the_notification(self, repo):
        channels = [ChannelDeliveryStatus(channel_type="push", status=NotificationStatus.PENDING)]

        assert await repo.insert_if_absent(_record("with-channels", channels=channels)) is True

        stored = await repo.get_for_user("with-channels", USER)
        assert stored is not None and stored.channels == channels

    async def test_a_recorded_outcome_keeps_its_error_and_skip_flag(self, repo):
        await repo.insert_if_absent(_record("failed"))
        await repo.claim_channel("failed", "email")
        outcome = ChannelDeliveryStatus(
            channel_type="email",
            status=NotificationStatus.FAILED,
            error_message="nope",
            skipped=True,
        )

        await repo.record_channel("failed", outcome)

        stored = await repo.get_for_user("failed", USER)
        assert stored is not None and stored.channels == [outcome]

    async def test_recording_an_outcome_leaves_another_notifications_claim_alone(self, repo):
        for notification_id in ("mine", "theirs"):
            await repo.insert_if_absent(_record(notification_id))
            await repo.claim_channel(notification_id, "email")

        await repo.record_channel(
            "mine", ChannelDeliveryStatus(channel_type="email", status=NotificationStatus.DELIVERED)
        )

        theirs = await repo.get_for_user("theirs", USER)
        assert theirs is not None
        assert [channel.status for channel in theirs.channels] == [NotificationStatus.PENDING]

    async def test_update_sets_status_and_its_timestamp(self, repo):
        await repo.create(_record("uuid-2"))
        read_at = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)

        updated = await repo.update(
            "uuid-2", NotificationUpdate(status=NotificationStatus.READ, read_at=read_at)
        )

        assert updated is not None
        assert (updated.status, updated.read_at) == (NotificationStatus.READ, read_at)

    async def test_record_content_rewrites_only_the_content(self, repo):
        await repo.create(_record("uuid-3"))
        content = NotificationContent(title="t", body="b", email_subject="s")

        await repo.record_content("uuid-3", content)

        fetched = await repo.get_for_user("uuid-3", USER)
        assert fetched is not None
        assert fetched.original_request == _request("uuid-3").model_copy(
            update={"content": content}
        )

    async def test_deleting_the_user_takes_the_notification_and_its_channels(self, repo, pg_engine):
        await repo.insert_if_absent(_record("gone"))
        await repo.claim_channel("gone", "inapp")

        assert await user_repository.delete(USER)

        assert await _rows(pg_engine, "SELECT count(*) FROM notification_channels") == [(0,)]


class TestListing:
    async def test_list_and_count_are_the_users_own_newest_first(self, repo):
        await repo.create(_record("a", created_at=datetime(2026, 11, 1, tzinfo=UTC)))
        await repo.create(_record("b", created_at=datetime(2026, 11, 2, tzinfo=UTC)))
        await repo.create(_record("c", user_id=OTHER))

        assert [n.id for n in await repo.list_for_user(USER)] == ["b", "a"]
        assert await repo.count_for_user(USER) == 2

    async def test_list_pages_with_limit_and_offset(self, repo):
        for day in range(1, 4):
            await repo.create(_record(f"d{day}", created_at=datetime(2026, 11, day, tzinfo=UTC)))

        page = await repo.list_for_user(USER, filters=NotificationListFilters(limit=1, offset=1))

        assert [n.id for n in page] == ["d2"]

    async def test_list_filters_by_status_type_source_and_channel(self, repo):
        await repo.create(_record("p", status=NotificationStatus.PENDING))
        await repo.create(
            _record(
                "r",
                status=NotificationStatus.READ,
                original_request=_request(
                    "r", type=NotificationType.ERROR, source=NotificationSourceEnum.WORKFLOW_FAILED
                ),
                channels=[
                    ChannelDeliveryStatus(channel_type="email", status=NotificationStatus.DELIVERED)
                ],
            )
        )

        async def ids(**filters: object) -> list[str]:
            listed = await repo.list_for_user(
                USER, filters=NotificationListFilters.model_validate(filters)
            )
            return [n.id for n in listed]

        assert await ids(status=NotificationStatus.READ) == ["r"]
        assert await ids(notification_type=NotificationType.ERROR) == ["r"]
        assert await ids(source=NotificationSourceEnum.WORKFLOW_FAILED) == ["r"]
        assert await ids(channel_type="email") == ["r"]
        assert await repo.count_for_user(USER, channel_type="inapp") == 0
        assert await repo.count_for_user(USER, status=NotificationStatus.READ) == 1


class TestMarkAllReadForUser:
    async def test_marks_every_delivered_notification_of_the_user_only(self, repo):
        for index in range(5):
            await repo.create(_record(f"bulk-{index}", status=NotificationStatus.DELIVERED))
        await repo.create(_record("read", status=NotificationStatus.READ))
        await repo.create(_record("pending", status=NotificationStatus.PENDING))
        await repo.create(_record("theirs", user_id=OTHER, status=NotificationStatus.DELIVERED))

        assert await repo.mark_all_read_for_user(USER) == 5

        statuses = {n.id: (n.status, n.read_at is not None) for n in await repo.list_for_user(USER)}
        assert statuses["bulk-3"] == (NotificationStatus.READ, True)
        assert statuses["pending"] == (NotificationStatus.PENDING, False)
        theirs = await repo.get_for_user("theirs", OTHER)
        assert theirs is not None and theirs.status == NotificationStatus.DELIVERED

    async def test_channel_type_filter_scopes_the_update(self, repo):
        for channel in ("inapp", "email"):
            await repo.create(
                _record(
                    channel,
                    status=NotificationStatus.DELIVERED,
                    channels=[
                        ChannelDeliveryStatus(
                            channel_type=channel, status=NotificationStatus.DELIVERED
                        )
                    ],
                )
            )

        assert await repo.mark_all_read_for_user(USER, channel_type="inapp") == 1
        email = await repo.get_for_user("email", USER)
        assert email is not None and email.status == NotificationStatus.DELIVERED


async def _edition_details(family: EditionFamily) -> BriefEditionNotification:
    weekly = family is EditionFamily.WEEKLY
    brief = BriefingModel(
        id="brief-1",
        user_id=USER,
        date=date(2026, 11, 8),
        kind=BriefingKind.WEEKLY if weekly else BriefingKind.DAILY,
        edition=EditionRender(key="k1"),
        payload=make_briefing_payload(
            template_family=family,
            stamp_city="bogota" if family is EditionFamily.POSTAL else None,
        ),
    )
    return BriefEditionNotification(
        kind=NotificationKind.BRIEFING_WEEKLY if weekly else NotificationKind.BRIEFING_DAILY,
        brief_url="https://heygaia.link/b1",
        card=await briefing_card(brief),
    )


class TestBriefNotificationsRoundTrip:
    """Regression: a brief card's None fields were dropped on save, then required on read."""

    @pytest.mark.parametrize("family", [*DAILY_FAMILY_WEIGHTS, EditionFamily.WEEKLY])
    async def test_an_edition_notification_stored_once_reads_back_as_saved(self, repo, family):
        await self._assert_round_trips(repo, await _edition_details(family))

    async def test_a_quiet_note_notification_reads_back_as_saved(self, repo):
        await self._assert_round_trips(
            repo, BriefNoteNotification(kind=NotificationKind.BRIEFING_NOTE)
        )

    async def _assert_round_trips(self, repo, details: NotificationDetails) -> None:
        request = _request("brief").model_copy(update={"details": details})
        assert await repo.insert_if_absent(_record("brief", original_request=request))

        fetched = await repo.get_for_user("brief", USER)

        assert fetched is not None and fetched.original_request.details == details


@pytest.mark.regression
async def test_a_redirect_that_keeps_the_notification_open_leaves_its_status(repo):
    """Regression: the handler asked to set status to None, which corrupted the stored notification."""
    action = NotificationAction(
        type=ActionType.REDIRECT,
        label="Open",
        config=ActionConfig(redirect=RedirectConfig(url="/todos", close_notification=False)),
    )
    request = _request(
        "redirect", content=NotificationContent(title="t", body="b", actions=[action])
    )
    await repo.create(
        _record("redirect", status=NotificationStatus.DELIVERED, original_request=request)
    )
    orchestrator = NotificationOrchestrator(email_renderers={})

    with patch.object(orchestrator_module.websocket_manager, "broadcast_to_user", AsyncMock()):
        result = await orchestrator.execute_action("redirect", action.id, USER, None)

    assert result.success
    stored = await repo.get_for_user("redirect", USER)
    assert stored is not None and stored.status == NotificationStatus.DELIVERED
    [executed] = stored.original_request.content.actions or []
    assert executed.executed is True


TODO_ID = "6812f0b3c9a14e2b7d5a9101"
WORKFLOW_ID = "6812f0b3c9a14e2b7d5a9102"
REMINDER_ID = "6812f0b3c9a14e2b7d5a9103"
APPROVAL_ID = "approval-1"
#: The bind values every PARENTS statement draws on.
PARENT_KEYS = {
    "user": USER,
    "todo": TODO_ID,
    "workflow": WORKFLOW_ID,
    "reminder": REMINDER_ID,
    "approval": APPROVAL_ID,
    "conversation": CONVERSATION_ID,
}
#: (insert, delete) for each kind of row a notification's details name.
PARENTS: dict[str, tuple[str, str]] = {
    "todo": (
        "INSERT INTO todos (id, user_id, title) VALUES (:todo, :user, 'Pay rent')",
        "DELETE FROM todos WHERE id = :todo",
    ),
    "workflow": (
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at) "
        "VALUES (:workflow, :user, 'Digest', 'manual', 'now', now())",
        "DELETE FROM workflows WHERE id = :workflow",
    ),
    "reminder": (
        "INSERT INTO reminders (id, user_id, payload) "
        'VALUES (:reminder, :user, \'{"title": "t", "body": "b"}\')',
        "DELETE FROM reminders WHERE id = :reminder",
    ),
    "approval": (
        "INSERT INTO approval_ledger (approval_id, conversation_id, user_id, fingerprint, tool_name)"
        " VALUES (:approval, :conversation, :user, 'fp', 'send_email')",
        "DELETE FROM approval_ledger WHERE approval_id = :approval",
    ),
    "conversation": (
        "SELECT 1",
        "DELETE FROM conversations WHERE conversation_id = :conversation",
    ),
}
#: Every typed detail column, read back by name.
DETAIL_COLUMNS_SQL = (
    "SELECT request_todo_id, request_workflow_id, request_reminder_id, request_approval_id,"
    " request_details_conversation_id, request_details FROM notifications"
)
#: (details naming a row, the kind of row, the column its id is stored in, the field holding it)
DETAIL_REFERENCES = [
    (
        TodoNotification(kind=NotificationKind.TODO, todo_id=TODO_ID),
        "todo",
        "request_todo_id",
        "todo_id",
    ),
    (
        TodoFailedNotification(kind=NotificationKind.TODO_FAILED, todo_id=TODO_ID, retry_count=3),
        "todo",
        "request_todo_id",
        "todo_id",
    ),
    (
        ReminderNotification(kind=NotificationKind.REMINDER, reminder_id=REMINDER_ID),
        "reminder",
        "request_reminder_id",
        "reminder_id",
    ),
    (
        WorkflowFailedNotification(kind=NotificationKind.WORKFLOW_FAILED, workflow_id=WORKFLOW_ID),
        "workflow",
        "request_workflow_id",
        "workflow_id",
    ),
    (
        WorkflowCompletedNotification(
            kind=NotificationKind.WORKFLOW_COMPLETED,
            workflow_id=WORKFLOW_ID,
            conversation_id=CONVERSATION_ID,
        ),
        "conversation",
        "request_details_conversation_id",
        "conversation_id",
    ),
    (
        ApprovalNotification(
            kind=NotificationKind.APPROVAL, conversation_id=CONVERSATION_ID, approval_id=APPROVAL_ID
        ),
        "approval",
        "request_approval_id",
        "approval_id",
    ),
    (
        QuestionNotification(kind=NotificationKind.QUESTION, conversation_id=CONVERSATION_ID),
        "conversation",
        "request_details_conversation_id",
        "conversation_id",
    ),
]


class TestDetailReferences:
    @pytest.fixture(autouse=True)
    async def _parents(self, repo, pg_engine) -> None:
        async with pg_engine.begin() as connection:
            for insert, _ in PARENTS.values():
                await connection.execute(text(insert), PARENT_KEYS)

    @pytest.mark.parametrize(("details", "parent", "column", "field"), DETAIL_REFERENCES)
    async def test_a_detail_id_is_stored_in_its_own_keyed_column(
        self, repo, pg_engine, details, parent, column, field
    ):
        await repo.create(_record("n", original_request=_request("n", details=details)))

        async with pg_engine.begin() as connection:
            [row] = (await connection.execute(text(DETAIL_COLUMNS_SQL))).mappings().all()

        assert row[column] == getattr(details, field)
        assert row["request_details"][field] is None
        fetched = await repo.get_for_user("n", USER)
        assert fetched is not None and fetched.original_request.details == details

    @pytest.mark.parametrize(("details", "parent", "column", "field"), DETAIL_REFERENCES)
    async def test_deleting_what_a_detail_names_keeps_the_notification_and_clears_the_id(
        self, repo, pg_engine, details, parent, column, field
    ):
        await repo.create(_record("n", original_request=_request("n", details=details)))

        async with pg_engine.begin() as connection:
            await connection.execute(text(PARENTS[parent][1]), PARENT_KEYS)

        fetched = await repo.get_for_user("n", USER)
        assert fetched is not None
        assert fetched.original_request.details == details.model_copy(update={field: None})

    async def test_a_detail_cannot_name_another_users_row(self, repo):
        details = TodoNotification(kind=NotificationKind.TODO, todo_id=TODO_ID)

        with pytest.raises(RepositoryError, match="notifications_request_todo_id_user_id_fkey"):
            await repo.create(
                _record("n", OTHER, original_request=_request("n", OTHER, details=details))
            )
