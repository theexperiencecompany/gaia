"""What a broadcast's email holds, and the words Mailroom shows when one cannot go."""

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.config.settings import settings
from app.constants.broadcasts import AudiencePlan, BroadcastStatus
from app.constants.email import EmailKind, EmailTopic
from app.models.broadcast_models import (
    AudienceDocument,
    AudienceRule,
    BroadcastCreate,
    BroadcastDocument,
    BroadcastSend,
    BroadcastUpdate,
)
from app.models.user_models import UserDocument
from app.services.broadcasts import drafts, sending
from app.services.notification.unsubscribe import build_unsubscribe_url
from app.utils.errors import AppError

DRAFTS, SENDING = "app.services.broadcasts.drafts", "app.services.broadcasts.sending"
BROADCAST = BroadcastDocument(
    id="6812f0b3c9a14e2b7d5a91cd",
    key="december_news_5a91cd",
    name="December news",
    subject="What's new",
    html='<p>Hey {{name}}</p><a href="{{unsubscribe_url}}">Unsubscribe</a>',
    audience_id="6812f0b3c9a14e2b7d5a91cc",
    updated_at=datetime(2026, 12, 25, 9, tzinfo=UTC),
)
APPROVED = BroadcastSend(people=20, updated_at=datetime(2026, 12, 25, 9, tzinfo=UTC))
AUDIENCE = AudienceDocument(
    id="6812f0b3c9a14e2b7d5a91cc", name="Paying", rule=AudienceRule(plan=AudiencePlan.PAYING)
)
READER = UserDocument(
    id="6812f0b3c9a14e2b7d5a91ce", email="mira@example.com", name="Mira <b>Holt</b>"
)


@pytest.fixture(autouse=True)
def secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "s" * 32)


@pytest.fixture
def broadcasts() -> Iterator[AsyncMock]:
    with patch(f"{DRAFTS}.broadcast_repository", new=AsyncMock()) as repository:
        repository.get.return_value = repository.lock.return_value = BROADCAST
        yield repository


@pytest.fixture
def audiences() -> Iterator[AsyncMock]:
    with patch(f"{DRAFTS}.audience_repository", new=AsyncMock()) as repository:
        repository.get.return_value = AUDIENCE
        yield repository


class TestTheEmail:
    @pytest.mark.parametrize(
        ("name", "greeted"),
        [("Mira Holt", "Mira"), (None, "there"), ("<b>Mira</b>", "&lt;b&gt;Mira&lt;/b&gt;")],
    )
    async def test_it_holds_the_readers_own_name_and_way_out(
        self, name: str | None, greeted: str
    ) -> None:
        reader = READER.model_copy(update={"name": name})
        with patch(f"{SENDING}.send_email", new=AsyncMock(return_value=True)) as send:
            assert await sending.send_broadcast(BROADCAST, reader) is True

        [[message], about] = send.await_args_list[0]
        link = build_unsubscribe_url(READER.id, EmailTopic.NEWS)
        assert message.html == f'<p>Hey {greeted}</p><a href="{link}">Unsubscribe</a>'
        assert message.to == ["mira@example.com"]
        assert message.sender == "Aryan from GAIA <aryan@news.heygaia.io>"
        assert message.reply_to == "aryan@heygaia.io"
        assert about == {
            "kind": EmailKind.NEWS,
            "user_id": READER.id,
            "step": "december_news_5a91cd",
        }

    async def test_a_real_copy_goes_once_and_a_test_says_so_and_can_be_sent_again(self) -> None:
        with patch(f"{SENDING}.send_email", new=AsyncMock(return_value=False)) as send:
            assert await sending.send_broadcast(BROADCAST, READER) is False
            await sending.send_broadcast(BROADCAST, READER, test=True)

        [real], [test] = (each.args for each in send.await_args_list)
        assert (real.subject, test.subject) == ("What's new", "[Test] What's new")
        assert real.idempotency_key == f"broadcast:{BROADCAST.id}:{READER.id}"
        assert test.idempotency_key != real.idempotency_key


async def test_a_day_is_counted_from_midnight_utc_wherever_the_server_is() -> None:
    late_in_new_york = datetime(2026, 12, 25, 22, tzinfo=ZoneInfo("America/New_York"))
    with (
        time_machine.travel(late_in_new_york, tick=False),
        patch(f"{SENDING}.broadcast_repository", new=AsyncMock()) as broadcasts,
        patch(f"{SENDING}.outbox_repository", new=AsyncMock()) as outbox,
    ):
        broadcasts.sending_ids.return_value = [BROADCAST.id]
        broadcasts.lock_sending.return_value = BROADCAST
        broadcasts.owed_since.return_value = BROADCAST.per_day
        outbox.emails_using_day.return_value = 0
        assert await sending.run_broadcasts() == 0

    midnight = datetime(2026, 12, 26, tzinfo=UTC)
    broadcasts.owed_since.assert_awaited_once_with(BROADCAST.id, midnight)
    outbox.emails_using_day.assert_awaited_once_with(midnight)
    broadcasts.next_waiting.assert_not_awaited()


class TestTheTest:
    async def test_it_goes_to_the_test_accounts_that_exist_and_take_news(
        self, broadcasts: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            settings,
            "BROADCAST_TEST_RECIPIENTS",
            ["c@example.com", "a@example.com", "b@example.com"],
        )
        people = {address: READER.model_copy(update={"email": address}) for address in "ac"}
        find = AsyncMock(side_effect=lambda address: people.get(address[0]))
        send = AsyncMock(side_effect=[False, True])
        with (
            patch(f"{DRAFTS}.user_repository.get_by_email", new=find),
            patch(f"{DRAFTS}.send_broadcast", new=send),
        ):
            assert await drafts.test_broadcast(BROADCAST.id) == ["c@example.com"]
        broadcasts.get.assert_awaited_once_with(BROADCAST.id)

        assert [each.args for each in send.await_args_list] == [
            (BROADCAST, people["a"]),
            (BROADCAST, people["c"]),
        ]
        assert all(each.kwargs == {"test": True} for each in send.await_args_list)
        broadcasts.start.assert_not_awaited()

    async def test_nobody_to_test_with_says_what_to_set(
        self, broadcasts: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "BROADCAST_TEST_RECIPIENTS", [])

        await _refused(
            lambda: drafts.test_broadcast(BROADCAST.id),
            "No test account can get it: set BROADCAST_TEST_RECIPIENTS to accounts with news on.",
        )


async def _refused(act: Callable[[], Awaitable[object]], message: str, status: int = 409) -> None:
    with pytest.raises(AppError) as refusal:
        await act()
    assert (refusal.value.message, refusal.value.status_code) == (message, status)


class TestWhatIsRefused:
    async def test_anything_about_a_broadcast_that_is_not_there(
        self, broadcasts: AsyncMock
    ) -> None:
        broadcasts.get.return_value = broadcasts.detail.return_value = None
        broadcasts.lock.return_value = None
        broadcasts.change_draft.return_value = None
        broadcasts.delete_draft.return_value = broadcasts.move.return_value = False

        for act in (
            lambda: drafts.get_broadcast(BROADCAST.id),
            lambda: drafts.change_broadcast(BROADCAST.id, BroadcastUpdate(subject="Hi")),
            lambda: drafts.delete_broadcast(BROADCAST.id),
            lambda: drafts.move_broadcast(BROADCAST.id, BroadcastStatus.PAUSED),
            lambda: drafts.start_broadcast(BROADCAST.id, APPROVED),
        ):
            await _refused(act, "No such broadcast.", 404)

    async def test_changing_deleting_or_moving_one_that_left(self, broadcasts: AsyncMock) -> None:
        broadcasts.get.return_value = BROADCAST.model_copy(update={"status": BroadcastStatus.SENT})
        broadcasts.change_draft.return_value = None
        broadcasts.delete_draft.return_value = broadcasts.move.return_value = False

        await _refused(
            lambda: drafts.change_broadcast(BROADCAST.id, BroadcastUpdate(subject="Hi")),
            "Only a draft can change.",
        )
        await _refused(
            lambda: drafts.delete_broadcast(BROADCAST.id), "Only a draft can be deleted."
        )
        await _refused(
            lambda: drafts.move_broadcast(BROADCAST.id, BroadcastStatus.PAUSED), "It is sent."
        )

    @pytest.mark.parametrize(
        ("broadcast", "message"),
        [
            ({"status": BroadcastStatus.PAUSED}, "It was already sent."),
            ({"subject": ""}, "Write a subject and the email first."),
            ({"html": ""}, "Write a subject and the email first."),
            ({"audience_id": None}, "Choose who gets it first."),
            (
                {"updated_at": datetime(2026, 12, 25, 9, 1, tzinfo=UTC)},
                "It changed after you approved it. Read it again first.",
            ),
        ],
    )
    async def test_sending_one_that_is_not_ready(
        self,
        broadcasts: AsyncMock,
        audiences: AsyncMock,
        broadcast: dict[str, object],
        message: str,
    ) -> None:
        broadcasts.lock.return_value = BROADCAST.model_copy(update=broadcast)

        await _refused(lambda: drafts.start_broadcast(BROADCAST.id, APPROVED), message)

        broadcasts.start.assert_not_awaited()

    async def test_choosing_an_audience_that_was_deleted(
        self, broadcasts: AsyncMock, audiences: AsyncMock
    ) -> None:
        audiences.get.return_value = None

        for act in (
            lambda: drafts.change_broadcast(BROADCAST.id, BroadcastUpdate(audience_id=AUDIENCE.id)),
            lambda: drafts.create_broadcast(BroadcastCreate(name="Hi", audience_id=AUDIENCE.id)),
        ):
            await _refused(act, "That audience is gone. Choose another.")

        broadcasts.change_draft.assert_not_awaited()
        broadcasts.create.assert_not_awaited()

    async def test_sending_to_an_audience_that_was_just_deleted(
        self, broadcasts: AsyncMock, audiences: AsyncMock
    ) -> None:
        audiences.get.return_value = None

        await _refused(
            lambda: drafts.start_broadcast(BROADCAST.id, APPROVED), "Choose who gets it first."
        )

    async def test_sending_to_far_more_people_than_were_shown(
        self, broadcasts: AsyncMock, audiences: AsyncMock
    ) -> None:
        broadcasts.start.return_value = 26

        await _refused(
            lambda: drafts.start_broadcast(BROADCAST.id, APPROVED),
            "It would go to 26 people now, not 20.",
        )

        broadcasts.lock.assert_awaited_once_with(BROADCAST.id)
        broadcasts.start.assert_awaited_once_with(BROADCAST.id, AUDIENCE.rule)
