"""Whether a held result waits for the daily brief, and its release when the loop stops carrying it."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError
import pytest
from tests.briefing_factories import make_briefing_payload
from tests.factories import make_user_id, stable_object_id
from tests.helpers import last_await, value_error_match
import time_machine

from app.constants.briefing import (
    DAILY_BRIEFING_WORKFLOW_KEY,
    WINBACK_THRESHOLD,
    BriefingRunOutcome,
    BriefItemSource,
)
from app.constants.notifications import LinkPurpose, NotificationKind
from app.constants.waits import WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.pending_brief_items import pending_brief_items_repository
from app.db.repositories.users import user_repository
from app.db.repositories.workflows import workflow_repository
from app.models.brief_document_models import BriefingModel
from app.models.brief_models import PendingBriefItemDocument
from app.models.brief_payload_models import BriefingMood
from app.models.briefing_state_models import (
    BriefingStateDocument,
    BriefingWindDown,
)
from app.models.notification.details_models import QuestionNotification
from app.models.notification.notification_models import notification_id
from app.models.tell_models import AskedWhere, HeldResults, QuestionAsk, TellLink
from app.models.user_activity_models import UserActivityDates
from app.models.user_models import UserDocument
from app.services.briefing import held
from app.utils.artifact_utils import FILE_LINKS

_NOW = datetime(2026, 10, 14, 8, tzinfo=UTC)


@dataclass
class _Seams:
    user: UserDocument
    state: BriefingStateDocument
    workflow: MagicMock
    last_active_at: datetime | None
    briefs: list[BriefingModel]
    notify: AsyncMock
    consume: AsyncMock


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Seams]:
    user_id = make_user_id()
    s = _Seams(
        user=UserDocument(
            email="user@example.com", id=user_id, created_at=_NOW - timedelta(days=60)
        ),
        state=BriefingStateDocument(user_id=user_id),
        workflow=MagicMock(id="wf_daily", activated=True),
        last_active_at=_NOW - timedelta(hours=1),
        briefs=[],
        notify=AsyncMock(),
        consume=AsyncMock(return_value=1),
    )

    async def find_system_workflow(uid: str, key: str) -> MagicMock | None:
        assert (uid, key) == (s.user.id, DAILY_BRIEFING_WORKFLOW_KEY)
        return s.workflow

    async def activity(_uid: str) -> UserActivityDates:
        return UserActivityDates(last_active_at=s.last_active_at)

    async def recent(_uid: str, **_kw: object) -> list[BriefingModel]:
        return s.briefs

    monkeypatch.setattr(workflow_repository, "find_system_workflow", find_system_workflow)
    monkeypatch.setattr(
        user_repository,
        "get",
        AsyncMock(side_effect=lambda uid: s.user if uid == user_id else None),
    )
    monkeypatch.setattr(user_repository, "get_activity_dates", activity)

    async def state_for(uid: str) -> BriefingStateDocument:
        # Anyone else's row is empty: a read for the wrong user finds no hold or dormancy.
        return s.state if uid == s.user.id else BriefingStateDocument(user_id=uid)

    monkeypatch.setattr(briefing_state_repository, "state_for", state_for)
    monkeypatch.setattr(briefing_repository, "list_recent", recent)

    async def list_for_user(uid: str, **_kw: object) -> list[PendingBriefItemDocument]:
        return (
            [
                PendingBriefItemDocument(
                    id="33112ee14ee469c3eb52fe90",
                    user_id=uid,
                    source=BriefItemSource.WORKFLOW,
                    workflow_id="wf_digest",
                    source_title="Digest",
                    conversation_id="c1",
                    text="Three new leads\nThe longest is from Acme.",
                )
            ]
            if uid == user_id
            else []
        )

    monkeypatch.setattr(pending_brief_items_repository, "list_for_user", list_for_user)
    monkeypatch.setattr(pending_brief_items_repository, "consume", s.consume)
    monkeypatch.setattr(held, "tell_user", s.notify)
    with time_machine.travel(_NOW, tick=False):
        yield s


def _brief(mood: BriefingMood, sent_at: datetime) -> BriefingModel:
    return BriefingModel(
        user_id=make_user_id(),
        date=sent_at.date(),
        payload=make_briefing_payload(date=sent_at.date(), mood=mood),
        created_at=sent_at,
    )


class TestBriefWillCarry:
    async def test_a_switched_on_awake_loop_carries(self, seams: _Seams) -> None:
        assert await held.brief_will_carry(seams.user.id)

    async def test_a_switched_off_daily_brief_does_not(self, seams: _Seams) -> None:
        seams.workflow.activated = False

        assert not await held.brief_will_carry(seams.user.id)

    async def test_a_dormant_loop_does_not(self, seams: _Seams) -> None:
        seams.state.wind_down = BriefingWindDown(wound_down_since=_NOW - timedelta(days=2))
        seams.last_active_at = _NOW - timedelta(days=5)

        assert not await held.brief_will_carry(seams.user.id)

    async def test_activity_since_dormancy_wakes_the_next_run_so_it_carries(
        self, seams: _Seams
    ) -> None:
        seams.state.wind_down = BriefingWindDown(wound_down_since=_NOW - timedelta(days=2))

        assert await held.brief_will_carry(seams.user.id)

    async def test_a_winback_backing_off_does_not(self, seams: _Seams) -> None:
        seams.last_active_at = _NOW - timedelta(days=30)
        seams.briefs = [
            _brief(
                BriefingMood.WINBACK if day == 0 else BriefingMood.CLEAR,
                _NOW - timedelta(days=day + 1),
            )
            for day in range(WINBACK_THRESHOLD)
        ]

        assert not await held.brief_will_carry(seams.user.id)

    async def test_a_workflow_whose_user_is_gone_fails_loud(
        self, seams: _Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(user_repository, "get", AsyncMock(return_value=None))

        with pytest.raises(
            LookupError, match=f"^Daily brief workflow wf_daily belongs to no user {seams.user.id}$"
        ):
            await held.brief_will_carry(seams.user.id)


class TestBriefCarriesToday:
    async def test_a_brief_still_to_run_today_carries(self, seams: _Seams) -> None:
        seams.workflow.trigger_config.next_run = _NOW + timedelta(hours=3)

        assert await held.brief_carries_today(seams.user.id)

    async def test_once_todays_brief_went_the_next_one_does_not(self, seams: _Seams) -> None:
        seams.workflow.trigger_config.next_run = _NOW + timedelta(hours=23)

        assert not await held.brief_carries_today(seams.user.id)

    async def test_today_is_the_users_own_day(self, seams: _Seams) -> None:
        seams.user.timezone = "Asia/Kolkata"
        # 08:00 UTC is 13:30 in Kolkata, so 20:00 UTC lands after the user's midnight.
        seams.workflow.trigger_config.next_run = _NOW + timedelta(hours=12)

        assert not await held.brief_carries_today(seams.user.id)

    async def test_a_brief_that_will_not_run_does_not(self, seams: _Seams) -> None:
        seams.workflow.activated = False
        seams.workflow.trigger_config.next_run = _NOW + timedelta(hours=3)

        assert not await held.brief_carries_today(seams.user.id)

    async def test_a_live_brief_with_no_next_run_fails_loud(self, seams: _Seams) -> None:
        seams.workflow.trigger_config.next_run = None

        with pytest.raises(LookupError, match="^Daily brief workflow wf_daily has no next run$"):
            await held.brief_carries_today(seams.user.id)


class TestReleaseAfterDailyRun:
    @pytest.mark.parametrize(
        "outcome", [BriefingRunOutcome.DORMANT, BriefingRunOutcome.WINBACK_BACKOFF]
    )
    async def test_a_run_the_loop_stopped_releases_what_was_held(
        self, seams: _Seams, outcome: BriefingRunOutcome
    ) -> None:
        seams.state.wind_down = BriefingWindDown(wound_down_since=_NOW - timedelta(days=2))
        seams.last_active_at = None

        await held.release_after_daily_run(seams.user.id, outcome)

        seams.notify.assert_awaited_once()
        seams.consume.assert_awaited_once()

    async def test_a_silent_day_releases_what_it_left_held(self, seams: _Seams) -> None:
        await held.release_after_daily_run(seams.user.id, BriefingRunOutcome.SILENT)

        request = last_await(seams.notify).args[0]
        assert (request.user_id, request.facts) == (
            seams.user.id,
            (HeldResults(results=("Digest: Three new leads\nThe longest is from Acme.",)),),
        )
        seams.consume.assert_awaited_once_with(seams.user.id, ["33112ee14ee469c3eb52fe90"])

    async def test_a_sent_brief_on_a_live_loop_leaves_the_rest_for_tomorrow(
        self, seams: _Seams
    ) -> None:
        await held.release_after_daily_run(seams.user.id, BriefingRunOutcome.SENT)

        seams.notify.assert_not_awaited()
        seams.consume.assert_not_awaited()


class TestReleaseOnTellMeNow:
    async def test_moving_a_held_workflow_to_now_releases_what_it_held(self, seams: _Seams) -> None:
        await held.release_on_tell_me_now(seams.user.id, ["wf_digest"], WorkflowDelivery.NOW)

        seams.consume.assert_awaited_once_with(seams.user.id, ["33112ee14ee469c3eb52fe90"])

    async def test_moving_another_workflow_to_now_leaves_this_one_held(self, seams: _Seams) -> None:
        await held.release_on_tell_me_now(seams.user.id, ["wf_other"], WorkflowDelivery.NOW)

        seams.notify.assert_not_awaited()
        seams.consume.assert_not_awaited()


class TestReleaseHeldItems:
    async def test_everything_held_goes_out_oldest_first_as_one_notification_keyed_by_its_items(
        self, seams: _Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def doc(held_id: str, title: str, text: str) -> PendingBriefItemDocument:
            return PendingBriefItemDocument(
                id=held_id,
                user_id=seams.user.id,
                source=BriefItemSource.WORKFLOW,
                workflow_id=f"wf-{held_id}",
                source_title=title,
                conversation_id=f"c-{held_id}",
                text=text,
            )

        stored = AsyncMock(
            return_value=[
                doc("f998fe06afa0cfbe73e0449d", "Digest", "Three new leads"),
                doc("33112ee14ee469c3eb52fe90", "Invoices", "All paid"),
            ]
        )
        monkeypatch.setattr(pending_brief_items_repository, "list_for_user", stored)

        await held.release_held_items(seams.user.id)

        stored.assert_awaited_once_with(seams.user.id, sort=[("created_at", 1)])
        request = last_await(seams.notify).args[0]
        assert request.id == notification_id(
            seams.user.id, "held_release", "33112ee14ee469c3eb52fe90,f998fe06afa0cfbe73e0449d"
        )
        # Oldest first, each result whole: GAIA words the message from them.
        assert request.facts == (
            HeldResults(results=("Digest: Three new leads", "Invoices: All paid")),
        )
        seams.consume.assert_awaited_once_with(
            seams.user.id, ["f998fe06afa0cfbe73e0449d", "33112ee14ee469c3eb52fe90"]
        )

    async def test_a_held_question_is_released_as_its_own_ask_with_its_chat_as_the_way_in(
        self, seams: _Seams, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        question = PendingBriefItemDocument(
            id="f998fe06afa0cfbe73e0449d",
            user_id=seams.user.id,
            source=BriefItemSource.ASK,
            todo_id="todo-1",
            source_title="Passport",
            conversation_id="todo-chat",
            ask_wait_id="wait-1",
            text="Which photo should I use?",
        )
        monkeypatch.setattr(
            pending_brief_items_repository, "list_for_user", AsyncMock(return_value=[question])
        )

        await held.release_held_items(seams.user.id)

        request = last_await(seams.notify).args[0]
        assert request.facts == (
            QuestionAsk(question="Which photo should I use?", answered=AskedWhere.IN_GAIA),
        )
        assert request.links == (
            TellLink(purpose=LinkPurpose.OPEN_CHAT, url=FILE_LINKS.conversation_page("todo-chat")),
        )
        assert request.conversation_id == "todo-chat"
        assert request.details == QuestionNotification(
            kind=NotificationKind.QUESTION, conversation_id="todo-chat"
        )
        assert (request.user_id, request.id) == (
            seams.user.id,
            notification_id(seams.user.id, "held_question", question.id),
        )


@pytest.mark.unit
class TestPendingBriefItemNamesOnlyItsOwnSource:
    @pytest.mark.parametrize(
        ("source", "workflow_id", "todo_id", "message"),
        [
            (BriefItemSource.TODO, "x1", None, "workflow_id belongs to a workflow's item"),
            (BriefItemSource.WORKFLOW, None, "x1", "todo_id belongs to a todo's item"),
        ],
    )
    def test_an_item_naming_the_other_sources_id_is_refused(
        self, source: BriefItemSource, workflow_id: str | None, todo_id: str | None, message: str
    ) -> None:
        with pytest.raises(ValidationError, match=value_error_match(message)):
            PendingBriefItemDocument(
                user_id=make_user_id(),
                source=source,
                source_title="Digest",
                conversation_id="c1",
                text="Three new leads",
                workflow_id=workflow_id,
                todo_id=todo_id,
            )

    @pytest.mark.parametrize(
        ("source", "ask_wait_id"),
        [(BriefItemSource.ASK, None), (BriefItemSource.TODO, "a-wait")],
    )
    def test_only_an_ask_names_the_question_it_stands_for_and_an_ask_always_does(
        self, source: BriefItemSource, ask_wait_id: str | None
    ) -> None:
        message = "ask_wait_id belongs to an ask's item, and an ask's item has one"
        with pytest.raises(ValidationError, match=value_error_match(message)):
            PendingBriefItemDocument(
                user_id=make_user_id(),
                source=source,
                source_title="Venue",
                conversation_id="c1",
                text="Which city?",
                ask_wait_id=ask_wait_id,
            )


@pytest.mark.parametrize(
    ("asked_by", "workflow_id", "todo_id"),
    [(WaiterKind.WORKFLOW, "owner-1", None), (WaiterKind.TODO, None, "owner-1")],
)
async def test_a_held_ask_names_the_todo_or_workflow_that_asked_so_tell_me_now_releases_it(
    asked_by: WaiterKind, workflow_id: str | None, todo_id: str | None
) -> None:
    create = AsyncMock()
    with patch.object(pending_brief_items_repository, "create", create):
        await held.hold_for_brief(
            make_user_id(),
            held.HeldSource(
                BriefItemSource.ASK,
                "owner-1",
                "Venue",
                "c1",
                ask_wait_id=stable_object_id("wait"),
                asked_by=asked_by,
            ),
            ["Which city?"],
        )

    item = last_await(create).args[0]
    assert (item.workflow_id, item.todo_id) == (workflow_id, todo_id)
    assert item.source_id == "owner-1"


async def test_a_held_todo_result_names_the_todo_and_no_workflow() -> None:
    create = AsyncMock()
    with patch.object(pending_brief_items_repository, "create", create):
        await held.hold_for_brief(
            make_user_id(),
            held.HeldSource(BriefItemSource.TODO, "todo-9", "Venue", "c1"),
            ["Booked"],
        )

    item = last_await(create).args[0]
    assert (item.workflow_id, item.todo_id) == (None, "todo-9")
