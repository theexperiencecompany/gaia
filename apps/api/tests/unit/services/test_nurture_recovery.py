"""Who gets which lifecycle email when, driven through the real hourly run.

Only the stores and the mail provider are faked: the step table, audience rule,
predicates, context builders and templates are the production ones.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html import unescape
import re
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.config.settings import settings
from app.constants.email import EMAIL_TOPICS, EmailKind, EmailTopic
from app.models.nurture_models import NurtureHistoryEntry, NurtureState, NurtureStepStatus
from app.models.payment_models import (
    PlanDuration,
    PlanResponse,
    PlanTier,
    SubscriptionDocument,
    SubscriptionStatus,
)
from app.models.user_models import UserDocument
from app.services.email import EmailMessage
from app.services.email.visit_tags import tag_visits
from app.services.notification.unsubscribe import build_unsubscribe_url
from app.services.nurture.service import run_nurture_sequence

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
READY = "GAIA can handle your inbox"
WHY = "what stopped you from trying GAIA?"
STOPPED = "finish setting up GAIA, two questions left"
OLD_SUBJECTS = {
    "Give GAIA one real job today",
    "Two minutes to finish setting up GAIA",
    "How is GAIA actually working for you?",
}
#: Signed up at 15:00 UTC on a Monday, the afternoon before the first send morning.
SIGNUP = datetime(2026, 6, 1, 15, 0, tzinfo=UTC)

ANSWERED = {"profession": "founder", "needs": ["inbox", "founder_competitors"]}


def _morning(days_after_signup: int, hour: int = 9) -> datetime:
    return datetime(2026, 6, 1, hour, 10, tzinfo=UTC) + timedelta(days=days_after_signup)


@dataclass
class World:
    """One account, its payments, and the mail that left."""

    preferences: dict[str, object] | None = field(default_factory=lambda: dict(ANSWERED))
    reached_price: bool = True
    answered_all: bool = True
    completed: bool = False
    name: str | None = "Priya Raman"
    timezone: str | None = "UTC"
    email_on: bool = True
    typed_message: bool = False
    access: bool = False
    locked: bool = False
    tips_on: bool = True
    deliverable: bool = True
    subscriptions: list[SubscriptionStatus] = field(default_factory=list)
    created_at: datetime = SIGNUP
    history: list[NurtureHistoryEntry] = field(default_factory=list)
    sent: list[EmailMessage] = field(default_factory=list)

    def stop_after_q1(self) -> None:
        self.preferences = {"profession": "founder"}
        self.answered_all = False
        self.reached_price = False

    def pay(self) -> None:
        self.access = True
        self.subscriptions = [SubscriptionStatus.ACTIVE]

    def user(self) -> UserDocument:
        steps = {"started": SIGNUP}
        if self.answered_all:
            steps["questions_answered"] = SIGNUP
        if self.reached_price:
            steps["paywall_reached"] = SIGNUP
        return UserDocument.model_validate(
            {
                "id": USER_ID,
                "email": "priya@example.com",
                "name": self.name,
                "timezone": self.timezone,
                "created_at": self.created_at,
                "notification_channel_prefs": {"email": self.email_on},
                "email_topic_prefs": {"tips": self.tips_on},
                "deletion": {"erase_after": SIGNUP + timedelta(days=14)} if self.locked else None,
                "onboarding": {
                    "completed": self.completed,
                    "preferences": self.preferences,
                    "steps_reached": steps,
                },
                "nurture": NurtureState(
                    completed_steps=[entry.step for entry in self.history], history=self.history
                ),
            }
        )

    async def run_at(self, instant: datetime) -> list[str]:
        """Run the sequence once at instant; return the subjects it sent."""
        before = len(self.sent)
        with time_machine.travel(instant, tick=False):
            await run_nurture_sequence()
        return [message.subject for message in self.sent[before:]]

    async def run_daily(self, days: int = 30) -> list[tuple[int, str]]:
        """Run at 09:10 UTC every day after signup; return (day, subject) of every send."""
        return [
            (day, subject)
            for day in range(1, days + 1)
            for subject in await self.run_at(_morning(day))
        ]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    world = World()

    async def send(message: EmailMessage, *, kind: EmailKind, user_id: str, step: str) -> bool:
        assert user_id == USER_ID  # erasing the account deletes its unsent mail
        # The "tips and check-ins" topic, whose off switch every one of these links to.
        assert EMAIL_TOPICS[kind] is EmailTopic.TIPS
        assert build_unsubscribe_url(USER_ID, EmailTopic.TIPS) in message.html
        # The web drops a step it cannot read from the visit (apps/web/src/lib/emailVisit.ts).
        assert re.fullmatch(r"[a-z0-9_]{1,64}", step)
        if not world.deliverable:
            return False
        world.sent.append(message)
        return True

    async def record(user_id: str, step_key: str, *, at: datetime, status: str) -> None:
        world.history.append(
            NurtureHistoryEntry.model_validate({"step": step_key, "at": at, "status": status})
        )

    async def candidates(*_: object, **__: object) -> list[UserDocument]:
        return [world.user()]

    async def paid(user_id: str) -> bool:
        assert user_id == USER_ID
        return world.access or not settings.deployment.enforces_plans

    async def subscriptions(user_id: str) -> list[SubscriptionDocument]:
        assert user_id == USER_ID
        return [
            SubscriptionDocument(user_id=USER_ID, dodo_subscription_id=f"sub_{i}", status=status)
            for i, status in enumerate(world.subscriptions)
        ]

    async def typed(user_id: str) -> bool:
        assert user_id == USER_ID
        return world.typed_message

    async def token_for(user_id: str) -> str:
        assert user_id == USER_ID
        return "opaque-token"

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "s" * 32)
    service = "app.services.nurture.service"

    async def plan(cycle: PlanDuration) -> PlanResponse:
        return _plan(cycle)

    with (
        patch(f"{service}.send_email", new=send),
        patch("app.services.nurture.context_builders.payment_service.get_pro_plan", new=plan),
        patch(f"{service}.log"),
        patch(f"{service}.can_email_users", new=AsyncMock(return_value=True)),
        patch(f"{service}.user_repository.find_nurture_candidates", new=candidates),
        patch(f"{service}.user_repository.record_nurture_step", new=record),
        patch("app.services.nurture.audience.is_paid", new=paid),
        patch(
            "app.services.nurture.audience.subscription_repository.list_for_user",
            new=subscriptions,
        ),
        patch(
            "app.services.nurture.predicates.conversation_repository.has_sent_message", new=typed
        ),
        patch(
            "app.services.nurture.predicates.conversation_repository.count_non_onboarding",
            new=AsyncMock(return_value=0),
        ),
        patch(
            "app.services.nurture.context_builders.why_left_repository.token_for",
            new=token_for,
        ),
    ):
        yield world


def _plan(cycle: PlanDuration) -> PlanResponse:
    return PlanResponse(
        id="6812f0b3c9a14e2b7d5a91ff",
        dodo_product_id="pdt_1",
        name="Pro",
        amount=3000 if cycle == PlanDuration.MONTHLY else 30000,
        currency="USD",
        duration=cycle,
        features=[],
        is_active=True,
        created_at=SIGNUP,
        updated_at=SIGNUP,
        plan_type=PlanTier.PRO,
    )


class TestNeverPaid:
    async def test_gets_two_emails_next_morning_and_two_days_later_then_nothing(
        self, world: World
    ) -> None:
        assert await world.run_daily() == [(1, READY), (3, WHY)]

    async def test_is_never_sent_the_three_old_steps(self, world: World) -> None:
        world.completed = True
        subjects = {subject for _, subject in await world.run_daily()}
        assert not subjects & OLD_SUBJECTS

    async def test_next_morning_is_nine_local_even_under_a_day_after_signup(
        self, world: World
    ) -> None:
        world.timezone = "Asia/Kolkata"
        assert await world.run_at(datetime(2026, 6, 2, 2, 40, tzinfo=UTC)) == []
        assert await world.run_at(datetime(2026, 6, 2, 3, 40, tzinfo=UTC)) == [READY]

    async def test_second_email_is_due_two_mornings_later_even_if_that_run_is_early(
        self, world: World
    ) -> None:
        await world.run_at(_morning(1) + timedelta(seconds=30))
        assert await world.run_at(_morning(3)) == [WHY]

    async def test_days_are_counted_on_the_persons_calendar_not_utc(self, world: World) -> None:
        # 20:00 UTC on 1 June is already 2 June in Kolkata, so 2 June is still signup day there.
        world.timezone = "Asia/Kolkata"
        world.created_at = datetime(2026, 6, 1, 20, 0, tzinfo=UTC)
        assert await world.run_at(datetime(2026, 6, 2, 3, 40, tzinfo=UTC)) == []
        assert await world.run_at(datetime(2026, 6, 3, 3, 40, tzinfo=UTC)) == [READY]

    async def test_without_a_timezone_nine_means_utc(self, world: World) -> None:
        world.timezone = None
        assert await world.run_at(_morning(1)) == [READY]

    async def test_who_stopped_in_the_questions_gets_one_email_about_that(
        self, world: World
    ) -> None:
        world.stop_after_q1()
        assert await world.run_daily() == [(1, STOPPED)]

    async def test_who_has_no_saved_answer_is_not_told_their_answers_are_saved(
        self, world: World
    ) -> None:
        world.stop_after_q1()
        world.preferences = None
        assert await world.run_daily() == []

    async def test_who_got_the_stopped_email_and_then_saw_the_price_gets_no_other(
        self, world: World
    ) -> None:
        world.stop_after_q1()
        await world.run_at(_morning(1))
        world.preferences = dict(ANSWERED)
        world.answered_all = True
        world.reached_price = True
        assert await world.run_daily() == []

    async def test_who_answered_but_never_saw_the_price_is_not_told_they_did(
        self, world: World
    ) -> None:
        world.reached_price = False
        assert await world.run_daily() == []

    async def test_a_failed_checkout_still_counts_as_never_paid(self, world: World) -> None:
        world.subscriptions = [SubscriptionStatus.FAILED, SubscriptionStatus.PENDING]
        assert await world.run_at(_morning(1)) == [READY]

    async def test_who_turned_tips_off_gets_nothing(self, world: World) -> None:
        world.tips_on = False
        assert await world.run_daily() == []

    async def test_what_could_not_be_queued_is_not_recorded_as_sent_nor_retried(
        self, world: World
    ) -> None:
        world.deliverable = False
        assert await world.run_daily() == []
        assert [(entry.step, entry.status) for entry in world.history] == [
            ("recovery_ready", NurtureStepStatus.SKIPPED)
        ]

    async def test_a_locked_account_is_owed_nothing(self, world: World) -> None:
        world.locked = True
        assert await world.run_daily() == []

    async def test_locking_after_the_first_email_stops_the_second(self, world: World) -> None:
        await world.run_at(_morning(1))
        world.locked = True
        assert await world.run_at(_morning(3)) == []

    async def test_who_turned_email_off_gets_nothing(self, world: World) -> None:
        world.email_on = False
        assert await world.run_daily() == []

    async def test_who_turns_email_off_after_the_first_gets_no_second(self, world: World) -> None:
        await world.run_at(_morning(1))
        world.email_on = False
        assert await world.run_at(_morning(3)) == []

    async def test_an_account_older_than_the_window_is_not_back_filled(self, world: World) -> None:
        world.created_at = SIGNUP - timedelta(days=10)
        assert await world.run_daily(days=5) == []


class TestPaying:
    async def test_paying_between_signup_and_the_send_stops_it(self, world: World) -> None:
        world.pay()
        world.completed = True
        world.typed_message = True
        subjects = [subject for _, subject in await world.run_daily(days=2)]
        assert READY not in subjects and subjects

    async def test_paying_after_the_first_stops_the_second(self, world: World) -> None:
        assert await world.run_at(_morning(1)) == [READY]
        world.pay()
        world.completed = True
        subjects = [subject for _, subject in await world.run_daily(days=10)]
        assert WHY not in subjects and READY not in subjects

    async def test_who_paid_and_lapsed_gets_neither_group(self, world: World) -> None:
        world.subscriptions = [SubscriptionStatus.FAILED, SubscriptionStatus.CANCELLED]
        world.completed = True
        world.typed_message = True
        assert await world.run_daily() == []


class TestMembers:
    async def test_the_check_in_goes_to_who_used_gaia(self, world: World) -> None:
        world.pay()
        world.completed = True
        world.typed_message = True
        world.created_at = SIGNUP
        assert await world.run_at(_morning(21)) == ["How is GAIA actually working for you?"]

    async def test_the_check_in_is_held_from_who_never_typed_anything(self, world: World) -> None:
        world.pay()
        world.completed = True
        assert await world.run_at(_morning(21)) == []

    async def test_partway_through_the_old_sequence_never_two_within_two_days(
        self, world: World
    ) -> None:
        world.created_at = SIGNUP - timedelta(days=1)
        world.history = [
            NurtureHistoryEntry.model_validate(
                {"step": "first_win", "at": _morning(0), "status": "sent"}
            )
        ]
        assert await world.run_daily() == [(2, READY), (4, WHY)]


class TestSelfHost:
    async def test_a_self_hosted_instance_sends_no_recovery_email(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        subjects = {subject for _, subject in await world.run_daily()}
        assert not subjects & {READY, WHY}


class TestRunningTwice:
    async def test_a_second_run_the_same_morning_sends_nothing(self, world: World) -> None:
        assert await world.run_at(_morning(1)) == [READY]
        assert await world.run_at(_morning(1) + timedelta(minutes=5)) == []

    async def test_a_run_that_lost_the_record_resends_under_the_same_key(
        self, world: World
    ) -> None:
        await world.run_at(_morning(1))
        world.history = []
        await world.run_at(_morning(1))
        first, second = world.sent
        assert first.idempotency_key == f"nurture-email:{USER_ID}:recovery_ready"
        assert second.idempotency_key == first.idempotency_key


def _read(message: EmailMessage) -> str:
    """Return the email's words as a reader sees them, one space apart."""
    body = re.sub(r"<[^>]+>", " ", message.html.split("</head>")[1])
    return " ".join(unescape(body).split())


_PITCH = "You signed up for GAIA, the personal assistant"
_ONE_OF_MANY = "And that's just one job. You can hand it anything."


class TestWhatTheEmailSays:
    async def test_the_inbox_email_is_short_text_and_one_button(self, world: World) -> None:
        await world.run_at(_morning(1))
        [message] = world.sent
        assert message.subject == "GAIA can handle your inbox"
        assert _read(message) == (
            f"Hey Priya, {_PITCH}, and said your inbox is out of control. "
            "Imagine tomorrow morning: 47 emails came in, 3 need you, and those replies are "
            f"already written. GAIA sorted the rest. {_ONE_OF_MANY} Hand it over "
            "$30 a month. Cancel anytime. Aryan, founder of GAIA "
            "Don't want these emails? Unsubscribe"
        )
        assert message.html.count("<a") == 2  # the button and Unsubscribe
        assert f'href="{settings.FRONTEND_URL}/onboarding"' in message.html
        assert message.sender == "Aryan from GAIA <aryan@heygaia.io>"
        assert message.reply_to == "aryan@heygaia.io"

    @pytest.mark.parametrize(
        ("need", "subject", "said"),
        [
            ("calendar", "GAIA can prepare your meetings", "and said you walk into meetings cold."),
            ("sales_leads", "GAIA can chase people for you", 'and picked "Leads going cold".'),
            ("reminders", "GAIA can remember it for you", 'and picked "Things I keep forgetting".'),
            ("tools", "GAIA can take on your mornings", 'and picked "Too many tools to juggle".'),
            (
                "founder_competitors",
                "GAIA can watch your competitors",
                "and said you never track your competitors.",
            ),
            ("finance_reports", "GAIA can do that report", 'and picked "Same report every week".'),
            (
                "product_specs",
                "GAIA can write the first draft",
                'and picked "Specs that take forever".',
            ),
            (
                "student_exams",
                "GAIA can get you ready for exams",
                "and said you're not ready for your exams.",
            ),
            (
                "creative_revisions",
                "GAIA can handle your inbox",
                'and picked "Client revisions piling up".',
            ),
        ],
    )
    async def test_each_need_says_what_they_did(
        self, world: World, need: str, subject: str, said: str
    ) -> None:
        world.preferences = {"profession": "founder", "needs": [need]}
        await world.run_at(_morning(1))
        [message] = world.sent
        assert message.subject == subject
        assert f"{_PITCH}, {said}" in _read(message)
        assert _ONE_OF_MANY in _read(message)

    @pytest.mark.parametrize(
        ("saved", "opening"),
        [
            (
                {"other_need": "<b>taxes</b>"},
                f"{_PITCH}, and told me what you want off your plate. Text it",
            ),
            ({}, f"{_PITCH}. Text it"),
        ],
    )
    async def test_without_a_picked_need_nothing_claims_what_they_picked(
        self, world: World, saved: dict[str, object], opening: str
    ) -> None:
        world.preferences = {"profession": "founder", **saved}
        await world.run_at(_morning(1))
        [message] = world.sent
        assert message.subject == "GAIA can take it off your plate"
        assert opening in _read(message)
        assert "You can hand it anything." in _read(message)
        assert "just one job" not in _read(message) and "taxes" not in message.html

    async def test_the_button_is_counted_as_a_visit_from_this_step(self, world: World) -> None:
        await world.run_at(_morning(1))
        tagged = tag_visits(world.sent[0].html, EmailKind.GETTING_STARTED, "recovery_ready")
        assert f"{settings.FRONTEND_URL}/onboarding?utm_source=gaia" in tagged
        assert "utm_campaign=getting_started&amp;utm_content=recovery_ready" in tagged

    async def test_without_a_name_the_greeting_drops_it(self, world: World) -> None:
        world.name = None
        await world.run_at(_morning(1))
        assert _read(world.sent[0]).startswith("Hey, You signed up")

    @pytest.mark.parametrize(
        ("saved", "subject", "body"),
        [
            (
                {"profession": "founder"},
                "finish setting up GAIA, two questions left",
                "stopped two questions before the end. Answer them and you'll see the price. "
                "Then GAIA can start.",
            ),
            (
                {"profession": "founder", "needs": ["inbox"]},
                "finish setting up GAIA, one question left",
                "stopped one question before the end. Answer it and you'll see the price. "
                "Then GAIA can start on your inbox.",
            ),
            (
                {"profession": "founder", "other_need": "taxes"},
                "finish setting up GAIA, one question left",
                "stopped one question before the end. Answer it and you'll see the price. "
                "Then GAIA can start on your list.",
            ),
        ],
    )
    async def test_the_stopped_email_counts_what_is_left(
        self, world: World, saved: dict[str, object], subject: str, body: str
    ) -> None:
        world.stop_after_q1()
        world.preferences = saved
        await world.run_at(_morning(1))
        [message] = world.sent
        assert message.subject == subject
        assert _read(message).startswith(
            f"Hey Priya, You started setting up GAIA, the personal assistant, and {body} "
            "Finish setting up, 30 seconds Aryan, founder of GAIA"
        )
        assert f'href="{settings.FRONTEND_URL}/onboarding"' in message.html

    async def test_the_second_email_is_four_text_links_without_the_id_or_address(
        self, world: World
    ) -> None:
        await world.run_at(_morning(1))
        await world.run_at(_morning(3))
        message = world.sent[1]
        assert _read(message).startswith(
            "Hey Priya, I'm Aryan, I make GAIA, the personal assistant you signed up for a few "
            "days ago. You got to the price and left. What stopped you? Tap one and I'll sort it "
            "out. It costs too much I'm not sure what it does The payment didn't go through "
            "Not now, stop emailing me Or just reply. I read every one. Aryan"
        )
        links = [
            unescape(part.split('"')[0])
            for part in message.html.split('href="')[1:]
            if "why-left" in part
        ]
        assert [link.split("reason=")[1] for link in links] == [
            "too_expensive",
            "unsure_what_it_does",
            "payment_failed",
            "not_now",
        ]
        base = f"{settings.HOST}/api/v1/nurture/why-left/opaque-token?"
        assert all(link.startswith(base) for link in links)
        assert not any(USER_ID in link or "priya" in link for link in links)
        assert "#00bbff" not in message.html
