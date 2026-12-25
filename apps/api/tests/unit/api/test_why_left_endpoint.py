"""The public "What stopped you?" pages: no session, and only the button records."""

from collections.abc import Iterator
from datetime import UTC, datetime
from html import unescape
import re
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.api.v1.middleware.auth import WorkOSAuthMiddleware
from app.api.v1.middleware.entitlement_allowlist import is_free_path
from app.config.settings import settings
from app.models.nurture_models import WhyLeftDocument
from app.models.payment_models import PlanDuration
from app.models.user_models import (
    AuthenticatedUser,
    OnboardingPreferences,
    OnboardingStatusResponse,
    OnboardingUser,
)
from app.services.nurture.why_left import record_why_left
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.notifications import NotificationUnsubscribed
from shared.py.analytics.catalog.onboarding import NurtureReasonGiven, WhyLeftReason
from tests.helpers import captured_wide_event, last_await

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PATH = "/api/v1/nurture/why-left/opaque-token?reason=payment_failed"
_REPO = "why_left_repository"


@pytest.fixture
def answers() -> Iterator[dict[str, object]]:
    """Fake a one-row store with the real first-answer-wins rule; yield the captured events."""
    state: dict[str, object] = {"reason": None, "capture": MagicMock()}

    async def get_by_token(token: str) -> WhyLeftDocument | None:
        if token != "opaque-token":
            return None
        return WhyLeftDocument(user_id=USER_ID, token=token)

    async def record_answer(token: str, reason: WhyLeftReason) -> str | None:
        assert token == "opaque-token"
        if state["reason"] is not None:
            return None
        state["reason"] = reason
        return USER_ID

    with (
        patch(f"app.api.v1.endpoints.nurture.{_REPO}.get_by_token", new=get_by_token),
        patch(f"app.services.nurture.why_left.{_REPO}.record_answer", new=record_answer),
        patch("app.services.nurture.why_left.capture", new=state["capture"]),
    ):
        yield state


@pytest.mark.parametrize("reason", [reason.value for reason in WhyLeftReason])
async def test_fetching_any_link_records_nothing_and_unsubscribes_nobody(
    unauthed_client: AsyncClient,
    answers: dict[str, object],
    account: dict[str, AsyncMock],
    reason: str,
) -> None:
    response = await unauthed_client.get(PATH.replace("payment_failed", reason))

    assert response.status_code == 200
    assert answers["reason"] is None
    account["prefs"].assert_not_awaited()
    assert USER_ID not in response.text
    assert 'content="light dark"' in response.text


async def test_the_page_records_once_and_only_the_first_answer(
    unauthed_client: AsyncClient, answers: dict[str, object]
) -> None:
    first = await unauthed_client.post(PATH)
    second = await unauthed_client.post(PATH.replace("payment_failed", "unsure_what_it_does"))

    assert first.status_code == second.status_code == 204
    assert answers["reason"] is WhyLeftReason.PAYMENT_FAILED
    capture = answers["capture"]
    assert isinstance(capture, MagicMock)
    capture.assert_called_once()
    user, event, dedupe = capture.call_args.args
    assert (user, event) == (UserId(USER_ID), NurtureReasonGiven(reason="payment_failed"))
    assert isinstance(dedupe, Dedupe) and dedupe.key == "why_left"
    assert dedupe.occurred_at <= datetime.now(UTC)


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_an_unknown_link_says_so_and_records_nothing(
    unauthed_client: AsyncClient, answers: dict[str, object], method: str
) -> None:
    response = await unauthed_client.request(
        method, "/api/v1/nurture/why-left/guess?reason=not_now"
    )

    assert response.status_code == 400
    assert _words(response.text) == (
        "This link is not valid. Reply to my email instead, I read every one."
    )
    assert answers["reason"] is None


async def test_an_answer_that_was_not_offered_is_refused(
    unauthed_client: AsyncClient, answers: dict[str, object]
) -> None:
    response = await unauthed_client.post("/api/v1/nurture/why-left/opaque-token?reason=nope")

    assert response.status_code == 422
    assert answers["reason"] is None


def test_the_pages_are_open_to_who_never_paid() -> None:
    assert is_free_path("/api/v1/nurture/why-left/opaque-token")


def test_the_pages_need_no_session() -> None:
    middleware = WorkOSAuthMiddleware(AsyncMock())
    assert any(PATH.startswith(prefix) for prefix in middleware.exclude_paths)


@pytest.fixture
def account() -> Iterator[dict[str, AsyncMock]]:
    """Fake the plan catalogue and the channel preference write."""
    prices = {PlanDuration.MONTHLY: 3000, PlanDuration.YEARLY: 30000}

    async def plan(cycle: PlanDuration) -> MagicMock:
        return MagicMock(amount=prices[cycle], currency="USD")

    with (
        patch("app.services.nurture.why_left.stop_email", new_callable=AsyncMock) as prefs,
        patch("app.api.v1.endpoints.nurture.payment_service.get_pro_plan", new=plan),
    ):
        yield {"prefs": prefs}


def _words(page: str) -> str:
    """Return what the page says, one space apart."""
    body = page.split("</head>")[1].split("<script>")[0]
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", body)).split())


@pytest.mark.parametrize(
    ("reason", "says", "target"),
    [
        (
            "too_expensive",
            "$25 a month if you pay yearly, $30 month by month. Student? Email me from your "
            "school address and I'll send you 40% off. aryan@heygaia.io See the plans",
            "/onboarding",
        ),
        ("unsure_what_it_does", "Here it is doing real work. See it work", ""),
        (
            "payment_failed",
            "Sorry about that. Try again, or write to me and I'll fix it with you. "
            "aryan@heygaia.io Try again",
            "/onboarding",
        ),
    ],
)
async def test_the_first_three_links_open_their_page_at_once_and_it_records_itself(
    unauthed_client: AsyncClient,
    answers: dict[str, object],
    account: dict[str, AsyncMock],
    reason: str,
    says: str,
    target: str,
) -> None:
    response = await unauthed_client.get(PATH.replace("payment_failed", reason))

    assert _words(response.text) == says
    assert "<form" not in response.text
    assert f'href="{settings.FRONTEND_URL}{target}"' in response.text
    assert 'fetch("", { method: "POST"' in unescape(response.text)


async def test_who_finds_it_too_expensive_is_offered_the_student_discount_under_the_prices(
    unauthed_client: AsyncClient, answers: dict[str, object], account: dict[str, AsyncMock]
) -> None:
    response = await unauthed_client.get(PATH.replace("payment_failed", "too_expensive"))

    text = unescape(response.text)
    offer = "Student? Email me from your school address and I'll send you 40% off."
    assert text.index("month by month.") < text.index(offer)
    assert 'href="mailto:aryan@heygaia.io?subject=Student%20discount"' in text


async def test_not_now_waits_for_its_button_then_turns_the_emails_off(
    unauthed_client: AsyncClient, answers: dict[str, object], account: dict[str, AsyncMock]
) -> None:
    not_now = PATH.replace("payment_failed", "not_now")
    page = await unauthed_client.get(not_now)
    assert "Stop emailing me" in page.text and "<script" not in page.text

    await unauthed_client.post(PATH)
    account["prefs"].assert_not_awaited()
    done = await unauthed_client.post(not_now)

    assert _words(done.text) == "Done. No more emails from me."
    account["prefs"].assert_awaited_once_with(USER_ID, None)


async def test_part_way_answers_are_stored_for_the_next_device(
    client: AsyncClient, fake_user: AuthenticatedUser
) -> None:
    with (
        patch("app.api.v1.endpoints.onboarding.log") as logged,
        patch(
            "app.api.v1.endpoints.onboarding.save_onboarding_draft", new_callable=AsyncMock
        ) as save,
    ):
        save.return_value = OnboardingUser(
            user_id=USER_ID,
            onboarding=OnboardingStatusResponse(
                completed=False,
                completed_at=None,
                phase=None,
                preferences=OnboardingPreferences.model_validate({}),
                first_message_conversation_id=None,
                getting_started_conversation_id=None,
            ),
        )
        response = await client.put(
            "/api/v1/onboarding/answers/draft", json={"profession": "founder"}
        )

    assert response.status_code == 200
    assert (response.json()["success"], response.json()["message"]) == (True, "Answers saved")
    user_id, draft = last_await(save).args
    assert user_id == fake_user.user_id
    assert draft.model_dump(exclude_unset=True) == {"profession": "founder"}
    stamped = {
        key: value for call in logged.set.call_args_list for key, value in call.kwargs.items()
    }
    assert stamped["user"] == {"id": fake_user.user_id}
    assert stamped["onboarding"] == {"operation": "save_draft_answers"}


async def test_the_press_is_on_the_wide_event(answers: dict[str, object]) -> None:
    async with captured_wide_event() as event:
        await record_why_left("opaque-token", USER_ID, WhyLeftReason.TOO_EXPENSIVE)

    assert event["user"]["id"] == USER_ID
    assert event["nurture"] == {"why_left": "too_expensive", "first_answer": True}


@pytest.mark.parametrize(
    ("reason", "unsubscribes"),
    [(reason, reason is WhyLeftReason.NOT_NOW) for reason in WhyLeftReason],
)
async def test_only_not_now_is_counted_as_unsubscribing(
    answers: dict[str, object],
    account: dict[str, AsyncMock],
    reason: WhyLeftReason,
    unsubscribes: bool,
) -> None:
    with patch("app.services.notification.opt_out.capture") as captured:
        await record_why_left("opaque-token", USER_ID, reason)

    events = [call.args[1] for call in captured.call_args_list]
    assert (NotificationUnsubscribed(topic="all") in events) is unsubscribes
    assert account["prefs"].await_count == int(unsubscribes)
