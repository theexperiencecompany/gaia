"""Broadcasts on a real Postgres: who a rule reaches, and that each of them gets one copy at most."""

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import await_lock_wait

from app.config.settings import settings
from app.constants.broadcasts import AudiencePlan, BroadcastStatus
from app.constants.email import EmailTopic
from app.constants.notifications import NotificationChannel
from app.constants.platform_links import Platform
from app.db.repositories.audiences import audience_repository
from app.db.repositories.broadcasts import broadcast_repository
from app.db.repositories.users import user_repository
from app.models.broadcast_models import (
    AudienceCount,
    AudienceDocument,
    AudienceRule,
    BroadcastCreate,
    BroadcastDetail,
    BroadcastDocument,
    BroadcastSend,
    BroadcastUpdate,
)
from app.models.payment_models import SubscriptionStatus
from app.models.user_models import UserDocument
from app.services.broadcasts import drafts, sending
from app.services.notification.channel_preferences import wants_email
from app.services.notification.opt_out import stop_email
from app.utils.errors import AppError
from shared.py.ids import new_object_id

EVERYONE = AudienceRule()
SENDING = "app.services.broadcasts.sending"
AUDIENCES = "app.db.repositories.audiences"

MakePerson = Callable[..., Awaitable[str]]


@pytest.fixture
def make_person(pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> MakePerson:
    """Add someone last seen seen_days ago, with whatever choices, subscription and chat app are given."""
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "s" * 32)

    async def make(
        *,
        seen_days: int | None = 1,
        joined_days: int = 400,
        channels: dict[str, bool] | None = None,
        topics: dict[str, bool] | None = None,
        subscribed: SubscriptionStatus | None = None,
        chat_app: Platform | None = None,
    ) -> str:
        now, user_id = datetime.now(UTC), new_object_id()
        await user_repository.create(
            UserDocument(
                id=user_id,
                email=f"{user_id}@example.com",
                name="Mira Holt",
                created_at=now - timedelta(days=joined_days),
                last_active_at=None if seen_days is None else now - timedelta(days=seen_days),
                notification_channel_prefs=channels,
                email_topic_prefs=topics,
            )
        )
        async with pg_engine.begin() as connection:
            if subscribed:
                await connection.execute(
                    text(
                        "INSERT INTO subscriptions (id, dodo_subscription_id, user_id, status)"
                        " VALUES (:id, :id, :user, :status)"
                    ),
                    {"id": new_object_id(), "user": user_id, "status": subscribed.value},
                )
            if chat_app:
                await connection.execute(
                    text(
                        "INSERT INTO user_platform_links (user_id, platform, platform_user_id)"
                        " VALUES (:user, :platform, :user)"
                    ),
                    {"user": user_id, "platform": chat_app.value},
                )
        return user_id

    return make


def _approved(draft: BroadcastDetail, people: int) -> BroadcastSend:
    return BroadcastSend(people=people, updated_at=draft.updated_at)


async def _started(
    people: int,
    *,
    per_day: int = 500,
    rule: AudienceRule = EVERYONE,
    name: str = "December news",
) -> BroadcastDetail:
    """Write a broadcast to everyone a rule reaches and start it."""
    audience = await audience_repository.create(AudienceDocument(name=name, rule=rule))
    draft = await drafts.create_broadcast(
        BroadcastCreate(
            name=name,
            subject="What's new",
            html='<p>Hey {{name}}</p><a href="{{unsubscribe_url}}">Unsubscribe</a>',
            audience_id=audience.id,
            per_day=per_day,
        )
    )
    return await drafts.start_broadcast(draft.id, _approved(draft, people))


async def _emails(engine: AsyncEngine) -> Counter[str]:
    """Count the emails owed to each person."""
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT user_id FROM outbox WHERE effect = 'email'"))
        return Counter(row.user_id for row in rows)


class TestWhoARuleReaches:
    @pytest.mark.parametrize("channel", [None, True, False])
    @pytest.mark.parametrize("news", [None, True, False])
    async def test_the_count_agrees_with_the_rule_every_email_is_sent_by(
        self, make_person: MakePerson, channel: bool | None, news: bool | None
    ) -> None:
        user_id = await make_person(
            channels=None if channel is None else {NotificationChannel.EMAIL.value: channel},
            topics=None if news is None else {EmailTopic.NEWS: news, EmailTopic.TIPS: False},
        )

        user = await user_repository.get(user_id)
        count = await audience_repository.count_people(EVERYONE)

        assert user is not None
        wants = wants_email(user, EmailTopic.NEWS)
        assert (count.people, count.turned_off) == (int(wants), int(not wants))

    async def test_each_part_of_a_rule_narrows_it(self, make_person: MakePerson) -> None:
        await make_person(subscribed=SubscriptionStatus.ACTIVE, chat_app=Platform.TELEGRAM)
        await make_person(subscribed=SubscriptionStatus.CANCELLED, seen_days=40)
        await make_person(subscribed=SubscriptionStatus.PENDING, seen_days=95, joined_days=100)
        await make_person(seen_days=None, joined_days=3)

        async def people(**parts: object) -> int:
            rule = AudienceRule.model_validate(parts)
            return (await audience_repository.count_people(rule)).people

        assert [await people(plan=plan) for plan in AudiencePlan] == [1, 1, 2]
        assert [await people(used_within_days=days) for days in (7, 60, 365)] == [2, 3, 4]
        assert [await people(unused_for_days=days) for days in (7, 60, 365)] == [2, 1, 0]
        assert [await people(joined_within_days=days) for days in (7, 200)] == [1, 2]
        assert await people(chat_app=Platform.TELEGRAM) == 1
        assert await people(chat_app=Platform.SLACK) == 0
        assert await people(plan=AudiencePlan.NEVER_PAID, joined_within_days=7) == 1
        assert await audience_repository.count_people(EVERYONE) == AudienceCount(
            people=4, turned_off=0, long_unseen=1
        )

    async def test_the_last_instant_of_a_period_belongs_to_one_side_only(
        self, make_person: MakePerson
    ) -> None:
        user = await user_repository.get(await make_person(seen_days=200, joined_days=400))
        assert user is not None
        assert user.last_active_at is not None
        assert user.created_at is not None

        async def at(now: datetime, rule: AudienceRule) -> AudienceCount:
            with patch(f"{AUDIENCES}.datetime") as clock:
                clock.now.return_value = now
                return await audience_repository.count_people(rule)

        month = timedelta(days=30)
        seen, joined = user.last_active_at + month, user.created_at + month
        assert (await at(seen, AudienceRule(used_within_days=30))).people == 0
        assert (await at(seen, AudienceRule(unused_for_days=30))).people == 1
        assert (await at(joined, AudienceRule(joined_within_days=30))).people == 0
        assert (await at(user.last_active_at + timedelta(days=90), EVERYONE)).long_unseen == 1

    async def test_who_turned_news_off_is_not_counted_among_the_long_unseen(
        self, make_person: MakePerson
    ) -> None:
        await make_person(seen_days=200)
        await make_person(seen_days=200, topics={EmailTopic.NEWS: False})

        assert await audience_repository.count_people(EVERYONE) == AudienceCount(
            people=1, turned_off=1, long_unseen=1
        )


class TestSending:
    async def test_two_broadcasts_at_once_and_a_draft_never_touch_each_other(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        paying, on_telegram = (
            AudienceRule(plan=AudiencePlan.PAYING, used_within_days=30),
            AudienceRule(chat_app=Platform.TELEGRAM),
        )
        both = await make_person(
            subscribed=SubscriptionStatus.ACTIVE, chat_app=Platform.TELEGRAM, seen_days=20
        )
        one = await make_person(subscribed=SubscriptionStatus.ACTIVE)
        await make_person(subscribed=SubscriptionStatus.ACTIVE, seen_days=40)
        draft = await drafts.create_broadcast(BroadcastCreate(name="Later", subject="Later"))
        first = await _started(2, rule=paying, name="Paying")
        second = await _started(1, rule=on_telegram, name="Telegram")

        assert (first.waiting, second.waiting) == (2, 1)
        assert sorted(await broadcast_repository.sending_ids()) == sorted([first.id, second.id])
        for broadcast, rule in ((first, paying), (second, on_telegram)):
            stored = await broadcast_repository.get(broadcast.id)
            assert stored is not None
            assert stored.rule == rule
            assert stored.started_at is not None
            assert datetime.now(UTC) - stored.started_at < timedelta(minutes=1)

        await drafts.move_broadcast(second.id, BroadcastStatus.PAUSED)
        assert (await drafts.get_broadcast(first.id)).status is BroadcastStatus.SENDING
        assert await broadcast_repository.lock_sending(second.id) is None
        await drafts.move_broadcast(second.id, BroadcastStatus.SENDING)
        for broadcast in (first, second):
            locked = await broadcast_repository.lock_sending(broadcast.id)
            assert locked is not None
            assert locked.id == broadcast.id

        started = await broadcast_repository.get(first.id)
        assert started is not None
        for missing in ({"rule": None}, {"started_at": None}):
            with pytest.raises(
                ValueError, match="^a broadcast that never started has nobody waiting$"
            ):
                await broadcast_repository.next_waiting(
                    started.model_copy(update={"rule": EVERYONE, **missing}), 1
                )
        asked = [draft.id, first.id, second.id]
        assert [await broadcast_repository.anyone_waiting(each) for each in asked] == [
            False,
            True,
            True,
        ]
        assert await sending.run_broadcasts() == 3
        assert await _emails(pg_engine) == {both: 2, one: 1}
        assert not await broadcast_repository.anyone_waiting(first.id)
        assert [
            (each.name, each.owed, each.waiting)
            for each in await broadcast_repository.list_newest()
        ] == [
            ("Telegram", 1, 0),
            ("Paying", 2, 0),
            ("Later", 0, 0),
        ]
        assert (await drafts.get_broadcast(draft.id)).status is BroadcastStatus.DRAFT

    async def test_what_left_today_counts_its_own_owed_copies_from_the_first_instant(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        person, stops = await make_person(chat_app=Platform.SLACK), await make_person()
        broadcast = await _started(2)
        other = await _started(1, rule=AudienceRule(chat_app=Platform.SLACK), name="Slack")
        await stop_email(stops, EmailTopic.NEWS)
        await sending.run_broadcasts()

        async with pg_engine.connect() as connection:
            left = await connection.scalar(
                text(
                    "SELECT settled_at FROM broadcast_recipients"
                    " WHERE broadcast_id = :id AND user_id = :user"
                ),
                {"id": broadcast.id, "user": person},
            )
        moment = timedelta(microseconds=1)
        assert await broadcast_repository.owed_since(broadcast.id, left) == 1
        assert await broadcast_repository.owed_since(broadcast.id, left + moment) == 0
        assert await broadcast_repository.owed_since(other.id, left - timedelta(hours=1)) == 1

    async def test_a_run_skips_a_broadcast_another_run_holds_instead_of_waiting_for_it(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        await make_person()
        await _started(1)

        async with pg_engine.begin() as another_run:
            await another_run.execute(text("SELECT 1 FROM broadcasts FOR UPDATE"))
            assert await asyncio.wait_for(sending.run_broadcasts(), timeout=10) == 0

        assert await sending.run_broadcasts() == 1

    async def test_everyone_gets_one_copy_with_their_own_name_and_link(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        people = [await make_person() for _ in range(3)]
        await make_person(topics={EmailTopic.NEWS: False})
        broadcast = await _started(3)

        assert await sending.run_broadcasts() == 3
        assert await sending.run_broadcasts() == 0

        assert await _emails(pg_engine) == dict.fromkeys(people, 1)
        done = await drafts.get_broadcast(broadcast.id)
        assert (done.status, done.owed, done.waiting) == (BroadcastStatus.SENT, 3, 0)
        assert done.finished_at is not None
        async with pg_engine.connect() as connection:
            [html] = await connection.scalars(
                text("SELECT DISTINCT left(payload->'message'->>'html', 15) FROM outbox")
            )
            links = await connection.scalar(
                text("SELECT count(DISTINCT payload->'message'->>'html') FROM outbox")
            )
        assert (html, links) == ("<p>Hey Mira</p>", 3)

    async def test_two_runs_at_once_never_mail_anyone_twice(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        people = [await make_person() for _ in range(6)]
        await _started(6)

        with patch(f"{SENDING}.EMAILS_PER_RUN", 2):
            for _ in range(6):
                await asyncio.gather(*(sending.run_broadcasts() for _ in range(3)))

        assert await _emails(pg_engine) == dict.fromkeys(people, 1)

    async def test_a_run_that_dies_halfway_owes_nothing_and_the_next_one_starts_over(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        people = [await make_person() for _ in range(3)]
        broadcast = await _started(3)
        real, sent = sending.send_broadcast, 0

        async def dies_on_the_second(broadcast: BroadcastDocument, user: UserDocument) -> bool:
            nonlocal sent
            sent += 1
            if sent == 2:
                raise asyncio.CancelledError
            return await real(broadcast, user)

        with (
            patch(f"{SENDING}.send_broadcast", dies_on_the_second),
            pytest.raises(asyncio.CancelledError),
        ):
            await sending.run_broadcasts()

        assert await _emails(pg_engine) == {}
        assert (await drafts.get_broadcast(broadcast.id)).waiting == 3
        assert await sending.run_broadcasts() == 3
        assert await _emails(pg_engine) == dict.fromkeys(people, 1)

    async def test_someone_who_opts_out_or_leaves_midway_gets_nothing(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        stays, stops, stops_all, leaves, erased = [await make_person() for _ in range(5)]
        broadcast = await _started(5)
        await stop_email(stops, EmailTopic.NEWS)
        await stop_email(stops_all, None)
        async with pg_engine.begin() as connection:
            await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": erased})
            await connection.execute(
                text(
                    "INSERT INTO account_deletions"
                    " (user_id, requested_at, erase_after, surface, plan, had_subscription)"
                    " VALUES (:id, now(), now() + interval '14 days', 'web', 'free', false)"
                ),
                {"id": leaves},
            )
        assert (await audience_repository.count_people(EVERYONE)).people == 1

        await sending.run_broadcasts()

        assert await _emails(pg_engine) == {stays: 1}
        done = await drafts.get_broadcast(broadcast.id)
        assert (done.status, done.owed, done.skipped) == (BroadcastStatus.SENT, 1, 3)

    async def test_someone_the_rule_no_longer_describes_gets_nothing_and_time_alone_drops_nobody(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        stays, pays = [await make_person(seen_days=20, joined_days=25) for _ in range(2)]
        rule = AudienceRule(
            plan=AudiencePlan.NEVER_PAID, used_within_days=30, joined_within_days=30
        )
        broadcast = await _started(2, rule=rule)
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO subscriptions (id, dodo_subscription_id, user_id, status)"
                    " VALUES (:id, :id, :user, 'active')"
                ),
                {"id": new_object_id(), "user": pays},
            )
            await connection.execute(
                text(
                    "UPDATE users SET last_active_at = last_active_at - interval '60 days',"
                    " created_at = created_at - interval '60 days'"
                )
            )
            await connection.execute(
                text("UPDATE broadcasts SET started_at = started_at - interval '60 days'")
            )

        assert await sending.run_broadcasts() == 2

        assert await _emails(pg_engine) == {stays: 1}
        done = await drafts.get_broadcast(broadcast.id)
        assert (done.status, done.owed, done.skipped) == (BroadcastStatus.SENT, 1, 1)

    async def test_someone_who_came_back_is_not_told_they_were_away(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        back = await make_person(seen_days=100)
        broadcast = await _started(1, rule=AudienceRule(unused_for_days=1))
        async with pg_engine.begin() as connection:
            # Paused for a week, and they came back on its second day.
            await connection.execute(
                text("UPDATE broadcasts SET started_at = now() - interval '7 days'")
            )
            await connection.execute(
                text("UPDATE users SET last_active_at = now() - interval '5 days' WHERE id = :id"),
                {"id": back},
            )

        await sending.run_broadcasts()

        assert await _emails(pg_engine) == {}
        assert (await drafts.get_broadcast(broadcast.id)).skipped == 1

    async def test_the_last_copy_finishes_it_even_when_that_fills_the_day(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        for _ in range(2):
            await make_person()
        broadcast = await _started(2, per_day=2)

        assert await sending.run_broadcasts() == 2

        assert (await drafts.get_broadcast(broadcast.id)).status is BroadcastStatus.SENT

    async def test_the_most_recently_seen_go_first_at_the_pace_it_was_given(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        old, never, recent = [await make_person(seen_days=days) for days in (300, None, 2)]
        await _started(3, per_day=2)

        assert [await sending.run_broadcasts() for _ in range(2)] == [2, 0]
        assert await _emails(pg_engine) == {recent: 1, old: 1}

        with patch(f"{SENDING}.datetime") as clock:
            clock.now.return_value = datetime.now(UTC) + timedelta(days=1)
            assert await sending.run_broadcasts() == 1
        assert await _emails(pg_engine) == {recent: 1, old: 1, never: 1}

    async def test_it_leaves_room_for_every_other_email(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        for _ in range(3):
            await make_person()
        await _started(3)

        with patch(
            f"{SENDING}.outbox_repository.emails_using_day",
            AsyncMock(side_effect=[1499, 1500, 1700]),
        ):
            settled = [await sending.run_broadcasts() for _ in range(3)]

        assert settled == [1, 0, 0]

    async def test_it_can_be_held_resumed_and_stopped(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        for _ in range(3):
            await make_person()
        broadcast = await _started(3)

        with patch(f"{SENDING}.EMAILS_PER_RUN", 1):
            await drafts.move_broadcast(broadcast.id, BroadcastStatus.PAUSED)
            assert await sending.run_broadcasts() == 0
            await drafts.move_broadcast(broadcast.id, BroadcastStatus.SENDING)
            assert await sending.run_broadcasts() == 1
            stopped = await drafts.move_broadcast(broadcast.id, BroadcastStatus.CANCELLED)
            assert await sending.run_broadcasts() == 0

        assert (stopped.status, stopped.owed, stopped.waiting) == (BroadcastStatus.CANCELLED, 1, 2)
        assert stopped.finished_at is not None
        for to in (BroadcastStatus.SENDING, BroadcastStatus.PAUSED, BroadcastStatus.CANCELLED):
            with pytest.raises(AppError, match="It is cancelled"):
                await drafts.move_broadcast(broadcast.id, to)


class TestADraft:
    @pytest.mark.parametrize(
        ("name", "words"),
        [("December news: 20% OFF!", "december_news_20_off_"), ("\u65b0\u95fb", "")],
    )
    async def test_its_key_is_its_name_in_plain_words_and_the_end_of_its_id(
        self, pg_engine: AsyncEngine, name: str, words: str
    ) -> None:
        draft = await drafts.create_broadcast(BroadcastCreate(name=name))

        assert draft.key == f"{words}{draft.id[18:]}"

    async def test_changing_one_leaves_the_others_and_a_long_list_is_cut(
        self, pg_engine: AsyncEngine
    ) -> None:
        one, two = [await drafts.create_broadcast(BroadcastCreate(name=name)) for name in "AB"]

        await drafts.change_broadcast(one.id, BroadcastUpdate(subject="Changed"))

        assert [each.subject for each in await broadcast_repository.list_newest()] == [
            "",
            "Changed",
        ]
        with patch("app.db.repositories.broadcasts._LISTED", 1):
            assert [each.id for each in await broadcast_repository.list_newest()] == [two.id]

    async def test_it_changes_until_it_is_sent_and_never_after(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        await make_person()
        broadcast = await _started(1)

        with pytest.raises(AppError, match="Only a draft can change"):
            await drafts.change_broadcast(broadcast.id, BroadcastUpdate(subject="Changed"))
        with pytest.raises(AppError, match="Only a draft can be deleted"):
            await drafts.delete_broadcast(broadcast.id)
        with pytest.raises(AppError, match="It was already sent"):
            await drafts.start_broadcast(broadcast.id, _approved(broadcast, 1))
        assert (await drafts.get_broadcast(broadcast.id)).subject == "What's new"

    async def test_choosing_an_audience_that_was_deleted_is_refused_in_words(
        self, pg_engine: AsyncEngine
    ) -> None:
        gone = new_object_id()
        draft = await drafts.create_broadcast(BroadcastCreate(name="Hi"))

        with pytest.raises(AppError, match="That audience is gone. Choose another."):
            await drafts.change_broadcast(draft.id, BroadcastUpdate(audience_id=gone))
        with pytest.raises(AppError, match="That audience is gone. Choose another."):
            await drafts.create_broadcast(BroadcastCreate(name="Hi", audience_id=gone))
        cleared = await drafts.change_broadcast(draft.id, BroadcastUpdate(audience_id=None))
        assert cleared.audience_id is None

    async def test_a_deleted_audience_leaves_the_draft_without_one(
        self, pg_engine: AsyncEngine
    ) -> None:
        audience = await audience_repository.create(AudienceDocument(name="All", rule=EVERYONE))
        draft = await drafts.create_broadcast(
            BroadcastCreate(
                name="Hi", subject="Hi", html="{{unsubscribe_url}}", audience_id=audience.id
            )
        )
        changed = await drafts.change_broadcast(draft.id, BroadcastUpdate(per_day=20))
        await audience_repository.delete(audience.id)

        assert (changed.per_day, changed.subject, changed.audience_id) == (20, "Hi", audience.id)
        with pytest.raises(AppError, match="Choose who gets it first"):
            await drafts.start_broadcast(draft.id, _approved(changed, 1))
        await drafts.delete_broadcast(draft.id)
        assert await broadcast_repository.list_newest() == []

    @pytest.mark.parametrize(
        ("shown", "starts"), [(20, True), (15, True), (14, False), (26, False)]
    )
    async def test_it_starts_only_for_about_as_many_people_as_were_shown(
        self, pg_engine: AsyncEngine, shown: int, starts: bool
    ) -> None:
        with patch.object(broadcast_repository, "start", AsyncMock(return_value=20)):
            if starts:
                await _started(shown)
            else:
                with pytest.raises(AppError, match=f"It would go to 20 people now, not {shown}"):
                    await _started(shown)

    async def test_a_send_refused_for_its_size_leaves_a_draft_and_nobody_waiting(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        for _ in range(3):
            await make_person()

        with pytest.raises(AppError, match="It would go to 3 people now, not 9"):
            await _started(9)

        [left] = await broadcast_repository.list_newest()
        assert (left.status, left.waiting, left.started_at) == (BroadcastStatus.DRAFT, 0, None)

    async def test_an_edit_that_lands_while_it_is_being_sent_stops_it(
        self, pg_engine: AsyncEngine, make_person: MakePerson
    ) -> None:
        await make_person()
        audience = await audience_repository.create(AudienceDocument(name="All", rule=EVERYONE))
        draft = await drafts.create_broadcast(
            BroadcastCreate(
                name="Hi", subject="Hi", html="{{unsubscribe_url}}", audience_id=audience.id
            )
        )

        async with pg_engine.begin() as editor:
            await editor.execute(text("UPDATE broadcasts SET subject = 'Not what was approved'"))
            sending_it = asyncio.create_task(drafts.start_broadcast(draft.id, _approved(draft, 1)))
            await await_lock_wait(pg_engine)

        with pytest.raises(
            AppError, match="It changed after you approved it. Read it again first."
        ):
            await sending_it
        assert (await drafts.get_broadcast(draft.id)).status is BroadcastStatus.DRAFT
