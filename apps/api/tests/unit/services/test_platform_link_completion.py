"""Link completion's side effects: whatever GAIA says after a link is sent from here.

A one-tap onboarding link hands over its composed first contact; any other new link gets the generic connected text.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.core.background.platform_chat import ChatPost
from app.constants.notifications import ProactiveMessageClass
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import UserMessage
from app.models.platform_models import PlatformLinkResult
from app.services.delivery.chat_channel import ChatChannel
from app.services.platform_link_completion import (
    FirstContact,
    PostLinkSideEffectError,
    account_linked_text,
    complete_platform_link,
)
from app.services.platform_link_service import AccountHasDifferentPlatformError
from app.utils.errors import AppError
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from tests.helpers import last_await

pytestmark = pytest.mark.usefixtures("onboarding_finish_on_link")

MODULE = "app.services.platform_link_completion"
USER_ID = "507f1f77bcf86cd799439011"
BUBBLES = ["Hey Aryan, I'm with you on WhatsApp now.", "Tell me one thing off your plate."]


def _linked(is_new_link: bool = True) -> PlatformLinkResult:
    return PlatformLinkResult(
        status="linked",
        platform="whatsapp",
        platform_user_id="wa-1",
        connected_at="2026-09-08T00:00:00Z",
        is_new_link=is_new_link,
    )


@pytest.fixture
def side_effects():
    post = AsyncMock(return_value=ChatPost.PUBLISHED)
    link = AsyncMock(return_value=_linked())
    with (
        patch(f"{MODULE}.PlatformLinkService.link_account", link),
        patch(f"{MODULE}.post_to_platform_chat", post),
        patch(f"{MODULE}.schedule_account_sync", MagicMock()),
        patch(f"{MODULE}.capture", MagicMock()),
    ):
        yield post, link


class TestPostLinkMessage:
    async def test_a_new_link_without_a_first_contact_gets_the_generic_text(
        self, side_effects
    ) -> None:
        post, _ = side_effects
        await complete_platform_link(USER_ID, "whatsapp", "wa-1")
        [call] = post.await_args_list
        assert call.kwargs["channel"] == ChatChannel(ConversationSource.WHATSAPP, "wa-1")
        assert call.kwargs["user"].user_id == USER_ID
        assert call.kwargs["message"].text == account_linked_text(ConversationSource.WHATSAPP)
        # The user is in the chat right now: quiet hours must not hold the answer to their tap.
        assert call.kwargs["message"].message_class is ProactiveMessageClass.USER_TRIGGERED

    async def test_a_repeat_link_without_a_first_contact_says_nothing(self, side_effects) -> None:
        post, link = side_effects
        link.return_value = _linked(is_new_link=False)
        await complete_platform_link(USER_ID, "whatsapp", "wa-1")
        post.assert_not_awaited()

    async def test_a_platform_with_no_bot_is_linked_in_silence(self, side_effects) -> None:
        post, _ = side_effects
        await complete_platform_link(USER_ID, "web", "w-1")
        post.assert_not_awaited()

    async def test_a_first_contact_replaces_the_generic_text(self, side_effects) -> None:
        post, _ = side_effects
        result = await complete_platform_link(
            USER_ID, "whatsapp", "wa-1", first_contact=FirstContact(BUBBLES)
        )
        [call] = post.await_args_list
        assert call.kwargs["message"].text == NEW_MESSAGE_BREAKER.join(BUBBLES)
        assert call.kwargs["message"].origin == "first_contact"
        assert result.is_new_link is True

    async def test_each_tap_is_answered_even_when_the_link_already_existed(
        self, side_effects
    ) -> None:
        post, link = side_effects
        link.return_value = _linked(is_new_link=False)
        for _ in range(2):
            await complete_platform_link(
                USER_ID, "whatsapp", "wa-1", first_contact=FirstContact(BUBBLES)
            )
        first, second = (call.kwargs["message"].notice_id for call in post.await_args_list)
        # One id would log the second answer as a repeat of the first, and send nothing.
        assert first != second

    async def test_what_the_user_sent_with_the_code_is_logged_before_the_greeting(
        self, side_effects
    ) -> None:
        post, _ = side_effects
        logged: list[object] = []

        ports = MagicMock()

        async def accept(used: object, conversation_id: str, user_id: str, entry: object) -> None:
            assert (used, conversation_id, user_id) == (ports, "conv-1", USER_ID)
            assert post.await_count == 0
            logged.append(entry)

        session = AsyncMock(return_value="conv-1")
        with (
            patch(f"{MODULE}.BotService.get_or_create_session", session),
            patch(f"{MODULE}.runtime_ports", return_value=ports),
            patch(f"{MODULE}.accept", accept),
        ):
            await complete_platform_link(
                USER_ID,
                "whatsapp",
                "wa-1",
                first_contact=FirstContact(BUBBLES, user_message="hey gaia"),
            )
        [said] = logged
        assert isinstance(said, UserMessage)
        # Flagged, so the chat model does not answer it on top of the greeting.
        assert (said.text, said.first_contact, said.surface) == (
            "hey gaia",
            True,
            ConversationSource.WHATSAPP,
        )
        platform, account, channel, user = last_await(session).args
        assert (platform, account, channel, user.user_id) == ("whatsapp", "wa-1", None, USER_ID)
        assert last_await(session).kwargs == {"is_dm": True}
        post.assert_awaited_once()


class TestPostCommitFailures:
    """A failure after the link is written is a different animal from a refusal.

    The link exists; a caller holding a single-use credential must spend it
    rather than hand it back, or the retry re-runs the greeting against a link
    that is already there. Reported, never swallowed.
    """

    async def test_a_greeting_that_cannot_be_logged_says_the_link_was_already_written(
        self, side_effects
    ) -> None:
        post, _ = side_effects
        log_down = RuntimeError("the conversation log is down")
        post.side_effect = log_down

        # The message is the only place the platform and the underlying failure
        # reach the operator: the caller re-raises it as-is.
        with pytest.raises(
            PostLinkSideEffectError,
            match="the whatsapp link was written but its follow-through failed: "
            "the conversation log is down",
        ) as excinfo:
            await complete_platform_link(
                USER_ID, "whatsapp", "wa-1", first_contact=FirstContact(BUBBLES)
            )

        assert excinfo.value.__cause__ is log_down

    async def test_a_refused_link_is_not_dressed_as_a_post_commit_failure(
        self, side_effects
    ) -> None:
        """Nothing was written, so the caller's credential is still good."""
        _, link = side_effects
        link.side_effect = AccountHasDifferentPlatformError("already has a different account")

        with pytest.raises(AppError) as excinfo:
            await complete_platform_link(USER_ID, "whatsapp", "wa-2")

        assert not isinstance(excinfo.value, PostLinkSideEffectError)


class TestLinkAnalytics:
    """integration_connected counts connections, not taps."""

    async def test_a_new_link_is_captured_once(self, side_effects) -> None:
        with patch(f"{MODULE}.capture") as capture:
            await complete_platform_link(USER_ID, "whatsapp", "wa-1")
        capture.assert_called_once_with(
            UserId(USER_ID), IntegrationConnected(integration_id="whatsapp", is_new_link=True)
        )

    async def test_a_repeat_link_is_not_captured_again(self, side_effects) -> None:
        """A re-link used to count as a fresh integration_connected, inflating the connection count with every tap."""
        _, link = side_effects
        link.return_value = _linked(is_new_link=False)
        with patch(f"{MODULE}.capture") as capture:
            await complete_platform_link(USER_ID, "whatsapp", "wa-1")
        capture.assert_not_called()


class TestLinkConflicts:
    """The two 409s are not interchangeable.

    PlatformAccountTakenError is proved end to end through the route in
    tests/unit/api/test_platform_links_endpoint.py::test_link_conflict; this
    is its sibling, where the conflict is on the GAIA side and the fix is the
    opposite one. The bots pick the message they show from code alone
    (libs/shared/ts/src/bots/link-codes.ts::classifyLinkFailure), so the
    exact body is a cross-language contract, not a message anyone may reword.
    """

    async def test_a_second_account_on_the_same_platform_names_the_conflict_the_user_owns(
        self, side_effects
    ) -> None:
        _, link = side_effects
        conflict = AccountHasDifferentPlatformError(
            "Your account already has a different whatsapp account linked"
        )
        link.side_effect = conflict

        with patch(f"{MODULE}.log") as mock_log, pytest.raises(AppError) as excinfo:
            await complete_platform_link(USER_ID, "whatsapp", "wa-2")

        error = excinfo.value
        assert error.status_code == 409
        assert error.to_dict() == {
            "message": "Your account already has a different whatsapp account linked",
            "why": "this GAIA account already has a different account on this platform",
            "fix": "disconnect the one you already have in settings, then link this one",
            # Not "platform_account_taken": telling this person to free the
            # account on the other GAIA account sends them after one that does
            # not exist.
            "code": "account_has_other_platform_account",
        }
        assert error.__cause__ is conflict
        # The audit line has to say WHICH conflict fired; both 409s share this
        # call site, and a bare ValueError name cannot tell them apart.
        mock_log.audit.assert_called_once_with(
            "platform account link rejected",
            actor=USER_ID,
            resource=hash_platform_user_id("wa-2"),
            provider="whatsapp",
            error_type="AccountHasDifferentPlatformError",
            error="Your account already has a different whatsapp account linked",
        )


class TestOnboardingFinishesWithTheLink:
    """A user who taps Start in Telegram and never returns to the web tab still finishes onboarding."""

    async def test_a_new_link_finishes_onboarding_for_its_user(
        self, side_effects, onboarding_finish_on_link: AsyncMock
    ) -> None:
        await complete_platform_link(USER_ID, "whatsapp", "wa-1")
        onboarding_finish_on_link.assert_awaited_once_with(USER_ID)

    async def test_a_repeat_link_does_not(
        self, side_effects, onboarding_finish_on_link: AsyncMock
    ) -> None:
        _, link = side_effects
        link.return_value = _linked(is_new_link=False)
        await complete_platform_link(USER_ID, "whatsapp", "wa-1")
        onboarding_finish_on_link.assert_not_awaited()

    async def test_a_failed_finish_is_a_follow_through_failure(
        self, side_effects, onboarding_finish_on_link: AsyncMock
    ) -> None:
        """The link is already written, so the caller must spend its single-use credential."""
        onboarding_finish_on_link.side_effect = RuntimeError("db down")
        with pytest.raises(PostLinkSideEffectError):
            await complete_platform_link(USER_ID, "whatsapp", "wa-1")
