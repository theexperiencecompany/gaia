"""The public "What stopped you?" pages: no session, and only the button records."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.api.v1.middleware.auth import WorkOSAuthMiddleware
from app.api.v1.middleware.entitlement_allowlist import is_free_path
from app.models.nurture_models import WhyLeftDocument
from app.models.user_models import (
    OnboardingPreferences,
    OnboardingStatusResponse,
    OnboardingUser,
)
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.onboarding import NurtureReasonGiven, WhyLeftReason
from tests.helpers import last_await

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


async def test_opening_the_link_shows_the_answer_and_records_nothing(
    unauthed_client: AsyncClient, answers: dict[str, object]
) -> None:
    response = await unauthed_client.get(PATH)

    assert response.status_code == 200
    assert "The payment broke" in response.text and 'method="post"' in response.text
    assert answers["reason"] is None
    assert USER_ID not in response.text


async def test_the_button_records_once_and_invites_them_to_say_more(
    unauthed_client: AsyncClient, answers: dict[str, object]
) -> None:
    first = await unauthed_client.post(PATH)
    second = await unauthed_client.post(PATH.replace("payment_failed", "just_looking"))

    assert first.status_code == second.status_code == 200
    assert "mailto:aryan@heygaia.io" in first.text
    assert answers["reason"] is WhyLeftReason.PAYMENT_FAILED
    capture = answers["capture"]
    assert isinstance(capture, MagicMock)
    capture.assert_called_once()
    user, event, dedupe = capture.call_args.args
    assert (user, event) == (UserId(USER_ID), NurtureReasonGiven(reason="payment_failed"))
    assert isinstance(dedupe, Dedupe) and dedupe.occurred_at <= datetime.now(UTC)


async def test_an_unknown_link_records_nothing(
    unauthed_client: AsyncClient, answers: dict[str, object]
) -> None:
    response = await unauthed_client.post("/api/v1/nurture/why-left/guess?reason=just_looking")

    assert response.status_code == 404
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


async def test_part_way_answers_are_stored_for_the_next_device(client: AsyncClient) -> None:
    with patch(
        "app.api.v1.endpoints.onboarding.save_onboarding_draft", new_callable=AsyncMock
    ) as save:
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
    assert last_await(save).args[1].model_dump(exclude_unset=True) == {"profession": "founder"}
