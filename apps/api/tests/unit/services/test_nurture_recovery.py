"""Who gets which lifecycle email when, driven through the real hourly run.

Only the stores and the mail provider are faked: the step table, audience rule,
predicates, context builders and templates are the production ones.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html import unescape
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.config.settings import settings
from app.models.nurture_models import NurtureHistoryEntry, NurtureState
from app.models.payment_models import (
    PlanDuration,
    PlanResponse,
    PlanTier,
    SubscriptionDocument,
    SubscriptionStatus,
)
from app.models.user_models import UserDocument
from app.services.email import EmailMessage
from app.services.nurture.service import run_nurture_sequence
from app.services.providers.provider_credentials_service import ProviderConfig

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
READY = "What GAIA would do with your inbox"
WHY = "Still thinking about it?"
STOPPED = "Two questions left"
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

    async def send(message: EmailMessage) -> None:
        world.sent.append(message)

    async def record(user_id: str, step_key: str, *, at: datetime, status: str) -> None:
        world.history.append(
            NurtureHistoryEntry.model_validate({"step": step_key, "at": at, "status": status})
        )

    async def candidates(*_: object, **__: object) -> list[UserDocument]:
        return [world.user()]

    async def paid(_: str) -> bool:
        return world.access or not settings.deployment.enforces_plans

    async def subscriptions(_: str) -> list[SubscriptionDocument]:
        return [
            SubscriptionDocument(user_id=USER_ID, dodo_subscription_id=f"sub_{i}", status=status)
            for i, status in enumerate(world.subscriptions)
        ]

    async def typed(_: str) -> bool:
        return world.typed_message

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "s" * 32)
    service = "app.services.nurture.service"

    async def plan(cycle: PlanDuration) -> PlanResponse:
        return _plan(cycle)

    with (
        patch(f"{service}.send_email", new=send),
        patch("app.services.nurture.context_builders.payment_service.get_pro_plan", new=plan),
        patch(f"{service}.capture"),
        patch(f"{service}.log"),
        patch(
            f"{service}.resolve_resend_config",
            new=AsyncMock(return_value=ProviderConfig(api_key="re-test")),
        ),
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
            new=AsyncMock(return_value="opaque-token"),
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
        assert first.idempotency_key and first.idempotency_key == second.idempotency_key


class TestWhatTheEmailSays:
    async def test_the_inbox_email_shows_a_first_morning_and_the_catalogue_price(
        self, world: World
    ) -> None:
        await world.run_at(_morning(1))
        [message] = world.sent
        html = unescape(message.html)
        assert message.subject == "What GAIA would do with your inbox"
        assert "Hey Priya," in html and "You said your inbox is out of control." in html
        assert "47 emails came in overnight" in html and "reply ready" in html
        assert "An example. $30 a month, cancel anytime." in html
        assert "Do this with my inbox" in html and "Unsubscribe" in html
        assert f"{settings.FRONTEND_URL}/onboarding?utm_source=nurture" in html
        assert message.reply_to == "aryan@heygaia.io"

    @pytest.mark.parametrize(
        ("need", "subject", "opening", "button"),
        [
            (
                "calendar",
                "What GAIA would do with your meetings",
                "You said you walk into meetings cold.",
                "Do this with my meetings",
            ),
            (
                "reminders",
                "What GAIA would do with your reminders",
                'You picked "Things I keep forgetting".',
                "Do this with my reminders",
            ),
            (
                "founder_competitors",
                "What GAIA would do with your competitors",
                'You picked "Competitors I never track".',
                "Do this with my competitors",
            ),
            (
                "tools",
                "What GAIA would do with your morning",
                'You picked "Too many tools to juggle".',
                "Do this with my morning",
            ),
            (
                "finance_reports",
                "What GAIA would do with your reports",
                'You picked "Same report every week".',
                "Do this with my reports",
            ),
            (
                "product_specs",
                "What GAIA would do with your drafts",
                'You picked "Specs that take forever".',
                "Do this with my drafts",
            ),
            (
                "student_exams",
                "What GAIA would do with your exam prep",
                'You picked "Exams I\'m not ready for".',
                "Do this with my exam prep",
            ),
            (
                "finance_numbers",
                "What GAIA would do with your follow-ups",
                'You picked "Chasing people for numbers".',
                "Do this with my follow-ups",
            ),
        ],
    )
    async def test_each_group_of_needs_gets_its_own_version(
        self, world: World, need: str, subject: str, opening: str, button: str
    ) -> None:
        world.preferences = {"profession": "founder", "needs": [need]}
        await world.run_at(_morning(1))
        [message] = world.sent
        html = unescape(message.html)
        assert message.subject == subject
        assert opening in html and button in html
        assert "47 emails" not in html

    async def test_without_a_picked_need_nothing_claims_what_they_picked(
        self, world: World
    ) -> None:
        world.preferences = {"profession": "founder", "other_need": "<b>taxes</b>"}
        await world.run_at(_morning(1))
        [message] = world.sent
        assert message.subject == "What GAIA would do with your inbox"
        assert "You told me what you want off your plate." in message.html
        assert "47 emails came in overnight" in message.html
        assert "taxes" not in message.html

    async def test_without_a_name_the_greeting_drops_it(self, world: World) -> None:
        world.name = None
        await world.run_at(_morning(1))
        assert "Hey," in world.sent[0].html and "None" not in world.sent[0].html

    async def test_all_three_greet_by_name_and_are_signed(self, world: World) -> None:
        await world.run_at(_morning(1))
        await world.run_at(_morning(3))
        first, second = world.sent
        world.sent.clear()
        world.history = []
        world.stop_after_q1()
        await world.run_at(_morning(1))
        for message in (first, second, world.sent[0]):
            text = " ".join(message.html.split())
            assert "Hey Priya," in text, message.subject
            assert ">Aryan</p>" in text or "> Aryan </p>" in text, message.subject

    async def test_not_now_is_the_quiet_button(self, world: World) -> None:
        await world.run_at(_morning(1))
        await world.run_at(_morning(3))
        buttons = [part.split("</a>")[0] for part in world.sent[1].html.split("<a")[1:]]
        answers = [button for button in buttons if "why-left" in button]
        assert ["#00bbff" in button for button in answers] == [True, True, True, False]

    @pytest.mark.parametrize(
        ("saved", "subject", "line"),
        [
            (
                {"profession": "founder"},
                "Two questions left",
                "You told me what you do and stopped there. Two questions left, "
                "then GAIA can start working for you.",
            ),
            (
                {"profession": "founder", "needs": ["inbox"]},
                "One question left",
                'You picked "Inbox out of control" and stopped there. One question left, '
                "then GAIA can start sorting your inbox.",
            ),
            (
                {"profession": "founder", "other_need": "<i>taxes</i>"},
                "One question left",
                'You picked "<i>taxes</i>" and stopped there. One question left, '
                "then GAIA can start working on it.",
            ),
        ],
    )
    async def test_the_stopped_email_counts_what_is_left_and_names_the_pick(
        self, world: World, saved: dict[str, object], subject: str, line: str
    ) -> None:
        world.stop_after_q1()
        world.preferences = saved
        await world.run_at(_morning(1))
        [message] = world.sent
        assert message.subject == subject
        assert "<i>" not in message.html
        assert line in " ".join(unescape(message.html).split())
        assert "Finish, 30 seconds" in message.html
        assert f"{settings.FRONTEND_URL}/onboarding?utm_source=nurture" in message.html

    async def test_second_email_has_a_link_per_answer_without_the_id_or_address(
        self, world: World
    ) -> None:
        await world.run_at(_morning(1))
        await world.run_at(_morning(3))
        html = unescape(world.sent[1].html)
        links = [part.split('"')[0] for part in html.split('href="')[1:] if "why-left" in part]
        assert [link.split("reason=")[1] for link in links] == [
            "too_expensive",
            "unsure_what_it_does",
            "payment_failed",
            "not_now",
        ]
        assert all("/opaque-token?" in link for link in links)
        assert not any(USER_ID in link or "priya" in link for link in links)
        for said in (
            "It costs too much",
            "See the yearly price, or get 40% off as a student",
            "No more emails from me",
        ):
            assert said in html
        assert "one minute" not in html
