"""Unit tests for bot card preparation, interactive actions, settling, and endpoints."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.endpoints import bot_cards as endpoint
from app.constants.auth import CONNECT_LINK_TTL_MINUTES
from app.constants.cache import BOT_CARD_ACTION_PREFIX, BOT_CARD_ACTION_TTL, BOT_CARD_PREFIX
from app.constants.chat import ConversationSource
from app.constants.integrations import MANAGED_BY_MCP
from app.constants.log_tags import LogTag
from app.models.mail_models import GmailToolResult
from app.schemas.bot_cards import (
    BotCardActionOutcome,
    BotCardActionRequest,
    BotCardActionResult,
    BotCardEntry,
    BotCardPrepareRequest,
    BotCardPrepareResponse,
)
from app.schemas.hil_schemas import ApprovalDecisionRequest
from app.services.bot.card_action_store import (
    ApprovalCardAction,
    CardActionKind,
    SendEmailCardAction,
    _StoredCard,
    _StoredCardAction,
    claim_card_action,
    load_card,
    load_card_action,
    mint_card_action,
    new_card_id,
    restore_card_action,
    spend_card_action,
    store_card,
)
from app.services.bot.card_actions import perform_card_action
from app.services.bot.card_buttons import BOT_ACTIONS_KEY, BOT_TAPPED_KEY, carries_buttons
from app.services.bot.card_settle import settle_card
from app.services.bot.cards import BotCardPrepareContext, prepare_bot_card
from app.services.hil.errors import (
    ApprovalRequestForbiddenError,
    ApprovalRequestNotFoundError,
)
from app.services.mail.mail_service import EmailContent
from app.utils.artifact_utils import FILE_LINKS
from tests.connector_factories import (
    ConnectorPreset,
    make_connector_doc,
    make_connector_spec,
    resolve_connector_doc,
)

pytestmark = pytest.mark.unit

_UID = "507f1f77bcf86cd799439011"


class TestPrepareBotCard:
    async def test_mints_connect_link_for_integration_connection_required(self) -> None:
        with (
            patch(
                "app.services.bot.cards.IntegrationResolver.resolve",
                new=AsyncMock(return_value=None),
            ) as resolve,
            patch(
                "app.services.bot.cards.build_connect_link_url",
                new=AsyncMock(return_value="https://gaia.test/connect/abc"),
            ) as mint,
        ):
            entry = await prepare_bot_card(
                "integration_connection_required",
                {"integration_id": "posthog", "reconnect_account": {"id": "acct-1"}},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        resolve.assert_awaited_once_with("posthog")
        mint.assert_awaited_once_with(_UID, "posthog", "acct-1")
        assert entry == BotCardEntry(
            tool_name="integration_connection_required",
            data={
                "integration_id": "posthog",
                "reconnect_account": {"id": "acct-1"},
                "connect_url": "https://gaia.test/connect/abc",
                "connect_url_valid_minutes": CONNECT_LINK_TTL_MINUTES,
            },
        )

    async def test_marks_needs_api_key_for_mcp_bearer_integration(self) -> None:
        resolved = SimpleNamespace(managed_by=MANAGED_BY_MCP, auth_type="bearer")
        with (
            patch(
                "app.services.bot.cards.settings",
                SimpleNamespace(FRONTEND_URL="https://gaia.test/appX/"),
            ),
            patch(
                "app.services.bot.cards.IntegrationResolver.resolve",
                new=AsyncMock(return_value=resolved),
            ),
            patch("app.services.bot.cards.build_connect_link_url", new=AsyncMock()) as mint,
        ):
            entry = await prepare_bot_card(
                "integration_connection_required",
                {"integration_id": "linear"},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        mint.assert_not_awaited()
        assert isinstance(entry.data, dict)
        assert entry.data["needs_api_key"] is True
        assert entry.data["connect_url_valid_minutes"] is None
        assert entry.data["connect_url"] == "https://gaia.test/appX/integrations"

    @pytest.mark.parametrize(
        ("preset", "conversation_id", "prepared"),
        [
            pytest.param(
                "rest",
                "c1",
                {
                    "connect_url": FILE_LINKS.conversation_page("c1"),
                    "connect_url_valid_minutes": None,
                    "needs_api_key": True,
                },
                id="a key goes in on the conversation's page",
            ),
            pytest.param(
                "rest",
                None,
                {
                    "connect_url": "https://gaia.test/integrations",
                    "connect_url_valid_minutes": None,
                    "needs_api_key": True,
                },
                id="with no conversation it goes in on the integrations page",
            ),
            pytest.param(
                "cli_login",
                "c1",
                {"connect_sent_in_chat": True},
                id="a sign-in posts its own link in the chat",
            ),
            pytest.param(
                "cli_login",
                None,
                {
                    "connect_url": "https://gaia.test/integrations",
                    "connect_url_valid_minutes": None,
                    "needs_api_key": False,
                },
                id="a sign-in with no chat to post in starts from the integrations page",
            ),
        ],
    )
    async def test_a_connector_never_gets_a_login_free_link_which_could_not_start_it(
        self, preset: ConnectorPreset, conversation_id: str | None, prepared: dict[str, object]
    ) -> None:
        connector = await resolve_connector_doc(
            make_connector_doc("conn-1", _UID, make_connector_spec(preset))
        )
        with (
            patch(
                "app.services.bot.cards.settings",
                SimpleNamespace(FRONTEND_URL="https://gaia.test"),
            ),
            patch(
                "app.services.bot.cards.IntegrationResolver.resolve",
                new=AsyncMock(return_value=connector),
            ),
            patch("app.services.bot.cards.build_connect_link_url", new=AsyncMock()) as mint,
        ):
            entry = await prepare_bot_card(
                "integration_connection_required",
                {"integration_id": "conn-1"},
                BotCardPrepareContext(user_id=_UID, conversation_id=conversation_id),
            )

        mint.assert_not_awaited()
        assert entry.data == {"integration_id": "conn-1", **prepared}

    async def test_connect_returns_raw_when_non_dict_or_already_linked_or_missing_id(self) -> None:
        with patch(
            "app.services.bot.cards.IntegrationResolver.resolve", new=AsyncMock()
        ) as resolve:
            non_dict = await prepare_bot_card(
                "integration_connection_required",
                ["bad"],
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )
            already = await prepare_bot_card(
                "integration_connection_required",
                {"integration_id": "gmail", "connect_url": "https://existing"},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )
            no_id = await prepare_bot_card(
                "integration_connection_required",
                {"connect_url": None},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )
            unknown_tool = await prepare_bot_card(
                "weather_data",
                {"temp": 72},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        resolve.assert_not_awaited()
        assert non_dict == BotCardEntry(tool_name="integration_connection_required", data=["bad"])
        assert already.data == {"integration_id": "gmail", "connect_url": "https://existing"}
        assert no_id.data == {"connect_url": None}
        assert unknown_tool == BotCardEntry(tool_name="weather_data", data={"temp": 72})

    async def test_falls_back_to_integrations_url_when_connect_link_fails(self) -> None:
        with (
            patch(
                "app.services.bot.cards.IntegrationResolver.resolve",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.bot.cards.build_connect_link_url", new=AsyncMock(return_value=None)
            ),
        ):
            entry = await prepare_bot_card(
                "integration_connection_required",
                {"integration_id": "gmail"},
                BotCardPrepareContext(user_id=_UID, conversation_id=None),
            )

        assert isinstance(entry.data, dict)
        assert str(entry.data["connect_url"]).endswith("/integrations")
        assert entry.data["connect_url_valid_minutes"] is None

    async def test_mints_approve_and_deny_buttons_for_waiting_approval_and_stores_card(
        self,
    ) -> None:
        minted = AsyncMock(side_effect=["tok-approve", "tok-deny"])
        store = AsyncMock()
        with (
            patch("app.services.bot.cards.new_card_id", return_value="card-1"),
            patch("app.services.bot.card_buttons.mint_card_action", new=minted),
            patch("app.services.bot.cards.store_card", new=store),
        ):
            entry = await prepare_bot_card(
                "approval_request",
                {
                    "approval_id": "appr-1",
                    "status": "waiting",
                    "description": {"headline": "Send fundraising brief"},
                },
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        assert isinstance(entry.data, dict)
        assert entry.data[BOT_ACTIONS_KEY] == {"approve": "tok-approve", "deny": "tok-deny"}
        store.assert_awaited_once_with("card-1", entry)
        assert len(minted.await_args_list) == 2
        first_action = minted.await_args_list[0].args[0]
        second_action = minted.await_args_list[1].args[0]
        assert first_action == ApprovalCardAction(
            kind=CardActionKind.APPROVE,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject='the approval "Send fundraising brief"',
        )
        assert second_action == ApprovalCardAction(
            kind=CardActionKind.DENY,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject='the approval "Send fundraising brief"',
        )

    async def test_skips_buttons_for_settled_approval(self) -> None:
        minted = AsyncMock()
        store = AsyncMock()
        with (
            patch("app.services.bot.card_buttons.mint_card_action", new=minted),
            patch("app.services.bot.cards.store_card", new=store),
        ):
            entry = await prepare_bot_card(
                "approval_request",
                {"approval_id": "appr-1", "status": "approved"},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        minted.assert_not_awaited()
        store.assert_not_awaited()
        assert entry.data == {"approval_id": "appr-1", "status": "approved"}

    async def test_mints_send_button_for_email_drafts(self) -> None:
        minted = AsyncMock(return_value="tok-send")
        store = AsyncMock()
        long_subject = "S" * 90
        with (
            patch("app.services.bot.cards.new_card_id", return_value="card-2"),
            patch("app.services.bot.card_buttons.mint_card_action", new=minted),
            patch("app.services.bot.cards.store_card", new=store),
        ):
            entry = await prepare_bot_card(
                "email_compose_data",
                [
                    {
                        "to": " vee@vc.com , bob@vc.com ",
                        "cc": "cc1@vc.com, cc2@vc.com",
                        "bcc": ["bcc@vc.com", " "],
                        "thread_id": "t-1",
                        "subject": long_subject,
                        "body": "Hi",
                        "draft_id": "d-1",
                    },
                    {"to": [], "subject": "No recipient", "body": "Skip"},
                ],
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        assert isinstance(entry.data, list)
        assert isinstance(entry.data[0], dict)
        assert entry.data[0][BOT_ACTIONS_KEY] == {"send": "tok-send"}
        assert isinstance(entry.data[1], dict)
        assert BOT_ACTIONS_KEY not in entry.data[1]
        assert carries_buttons({"nested": entry.data}) is True
        assert carries_buttons({"nested": [{"a": 1}]}) is False
        sent_action = minted.await_args_list[0].args[0]
        assert sent_action == SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com", "bob@vc.com"],
            cc=["cc1@vc.com", "cc2@vc.com"],
            bcc=["bcc@vc.com"],
            thread_id="t-1",
            subject_line=long_subject,
            body="Hi",
            draft_id="d-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject=f'the email draft to vee@vc.com, bob@vc.com "{"S" * 77}..."',
        )
        store.assert_awaited_once_with("card-2", entry)

    async def test_email_draft_defaults_empty_subject_body_and_clips_at_80_chars(self) -> None:
        minted = AsyncMock(return_value="tok-send")
        exact_80 = "A" * 80
        with (
            patch("app.services.bot.cards.new_card_id", return_value="card-2"),
            patch("app.services.bot.card_buttons.mint_card_action", new=minted),
            patch("app.services.bot.cards.store_card", new=AsyncMock()),
        ):
            await prepare_bot_card(
                "email_compose_data",
                [
                    {"to": ["a@x.com"], "subject": None, "body": None},
                    {"to": ["b@x.com"], "subject": exact_80, "body": ""},
                ],
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        first = minted.await_args_list[0].args[0]
        second = minted.await_args_list[1].args[0]
        assert first.subject_line == ""
        assert first.body == ""
        assert first.subject == 'the email draft to a@x.com ""'
        assert second.subject == f'the email draft to b@x.com "{exact_80}"'

    async def test_skips_minting_and_storing_when_approval_or_draft_shapes_invalid(self) -> None:
        store = AsyncMock()
        with (
            patch("app.services.bot.cards.new_card_id", return_value="card-3"),
            patch(
                "app.services.bot.card_buttons.mint_card_action", new=AsyncMock(return_value=None)
            ),
            patch("app.services.bot.cards.store_card", new=store),
        ):
            bad_approval = await prepare_bot_card(
                "approval_request",
                "not-dict",
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )
            bad_drafts = await prepare_bot_card(
                "email_compose_data",
                {"bad": True},
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )
            unminted_draft = await prepare_bot_card(
                "email_compose_data",
                ["raw-str", {"to": ["a@b.com"], "subject": "", "body": ""}],
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        store.assert_not_awaited()
        assert bad_approval.data == "not-dict"
        assert bad_drafts.data == {"bad": True}
        assert isinstance(unminted_draft.data, list)
        assert isinstance(unminted_draft.data[1], dict)
        assert BOT_ACTIONS_KEY not in unminted_draft.data[1]


class TestSettleCard:
    def test_settles_approved_card_and_preserves_tapped_id(self) -> None:
        card = BotCardEntry(
            tool_name="approval_request",
            data={"approval_id": "appr-1", "status": "waiting", BOT_ACTIONS_KEY: {"approve": "t1"}},
        )
        settled = settle_card(card, "t1", CardActionKind.APPROVE, BotCardActionOutcome.DONE)
        assert settled.data == {
            "approval_id": "appr-1",
            "status": "approved",
            "outcome": "approved",
            BOT_TAPPED_KEY: "t1",
        }

    def test_settles_with_state_override_for_already_decided(self) -> None:
        card = BotCardEntry(
            tool_name="approval_request",
            data={"approval_id": "appr-1", "status": "waiting", BOT_ACTIONS_KEY: {"approve": "t1"}},
        )
        settled = settle_card(
            card,
            "t1",
            CardActionKind.APPROVE,
            BotCardActionOutcome.ALREADY_DONE,
            state_override={"status": "denied", "outcome": "denied"},
        )
        assert settled.data == {
            "approval_id": "appr-1",
            "status": "denied",
            "outcome": "denied",
            BOT_TAPPED_KEY: "t1",
        }

    def test_settles_non_done_without_override_and_leaves_unmatched_items_intact(self) -> None:
        card = BotCardEntry(
            tool_name="email_compose_data",
            data={
                "wrapper": {
                    "nested": {"to": ["a@b.com"], BOT_ACTIONS_KEY: {"send": "t-target"}},
                    "sibling": {"to": ["c@d.com"], BOT_ACTIONS_KEY: {"send": "t-other"}},
                },
                "items": ["plain", {"keep": 1}],
            },
        )
        settled = settle_card(
            card, "t-target", CardActionKind.SEND_EMAIL, BotCardActionOutcome.EXPIRED
        )
        assert settled.data == {
            "wrapper": {
                "nested": {"to": ["a@b.com"], BOT_TAPPED_KEY: "t-target"},
                "sibling": {"to": ["c@d.com"], BOT_ACTIONS_KEY: {"send": "t-other"}},
            },
            "items": ["plain", {"keep": 1}],
        }


class TestPerformCardAction:
    async def test_returns_expired_for_unknown_or_wrong_user(self) -> None:
        other_action = ApprovalCardAction(
            kind=CardActionKind.APPROVE,
            approval_id="appr-1",
            user_id="owner",
            conversation_id="c1",
            card_id="card-1",
            subject="x",
        )
        with patch(
            "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=None)
        ):
            res_missing = await perform_card_action("t1", _UID, ConversationSource.TELEGRAM)
        with patch(
            "app.services.bot.card_actions.load_card_action",
            new=AsyncMock(return_value=other_action),
        ):
            res_wrong_user = await perform_card_action(
                "t1", "intruder", ConversationSource.TELEGRAM
            )

        assert res_missing.outcome is BotCardActionOutcome.EXPIRED
        assert res_wrong_user.outcome is BotCardActionOutcome.EXPIRED

    async def test_decides_approval_via_ledger_and_settles_card(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.APPROVE,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="x",
        )
        stored_card = BotCardEntry(
            tool_name="approval_request",
            data={"approval_id": "appr-1", "status": "waiting", BOT_ACTIONS_KEY: {"approve": "t1"}},
        )
        ledger_result = SimpleNamespace(committed=True, outcome=None)
        spend = AsyncMock()
        store = AsyncMock()
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.decide_ledger_card",
                new=AsyncMock(return_value=ledger_result),
            ) as decide,
            patch("app.services.bot.card_actions.spend_card_action", new=spend),
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ) as load,
            patch("app.services.bot.card_actions.store_card", new=store),
            patch("app.services.bot.card_actions.log") as action_log,
        ):
            res = await perform_card_action("t1", _UID, ConversationSource.TELEGRAM)

        decide.assert_awaited_once_with(
            "appr-1",
            user_id=_UID,
            tap=ApprovalDecisionRequest(decision="approve"),
        )
        spend.assert_awaited_once_with("t1")
        load.assert_awaited_once_with("card-1")
        assert res.outcome is BotCardActionOutcome.DONE
        assert res.message == "Approved."
        assert res.card == BotCardEntry(
            tool_name="approval_request",
            data={
                "approval_id": "appr-1",
                "status": "approved",
                "outcome": "approved",
                BOT_TAPPED_KEY: "t1",
            },
        )
        store.assert_awaited_once_with("card-1", res.card)
        action_log.set_ns.assert_called_once_with("bot_card_action", outcome="done")

    async def test_denies_approval_with_deny_decision_and_message(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.DENY,
            approval_id="appr-2",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="x",
        )
        stored_card = BotCardEntry(
            tool_name="approval_request",
            data={"approval_id": "appr-2", "status": "waiting", BOT_ACTIONS_KEY: {"deny": "t2"}},
        )
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.decide_ledger_card",
                new=AsyncMock(return_value=SimpleNamespace(committed=True, outcome=None)),
            ) as decide,
            patch("app.services.bot.card_actions.spend_card_action", new=AsyncMock()),
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ),
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()),
        ):
            res = await perform_card_action("t2", _UID, ConversationSource.SLACK)

        decide.assert_awaited_once_with(
            "appr-2",
            user_id=_UID,
            tap=ApprovalDecisionRequest(decision="deny"),
        )
        assert res.message == "Denied."
        assert res.card is not None and isinstance(res.card.data, dict)
        assert res.card.data["status"] == "denied"

    async def test_already_decided_approval_uses_existing_outcome(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.APPROVE,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="x",
        )
        stored_card = BotCardEntry(
            tool_name="approval_request",
            data={"approval_id": "appr-1", "status": "waiting", BOT_ACTIONS_KEY: {"approve": "t1"}},
        )
        ledger_result = SimpleNamespace(committed=False, outcome=SimpleNamespace(value="denied"))
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.decide_ledger_card",
                new=AsyncMock(return_value=ledger_result),
            ),
            patch("app.services.bot.card_actions.spend_card_action", new=AsyncMock()),
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ),
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()),
        ):
            res = await perform_card_action("t1", _UID, ConversationSource.SLACK)

        assert res.outcome is BotCardActionOutcome.ALREADY_DONE
        assert res.message == "This request was already decided."
        assert res.card is not None and res.card.data == {
            "approval_id": "appr-1",
            "status": "denied",
            "outcome": "denied",
            BOT_TAPPED_KEY: "t1",
        }

    async def test_undecidable_or_missing_approval_leaves_card_unset(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.DENY,
            approval_id="appr-missing",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="x",
        )
        for exc_or_result in (
            ApprovalRequestNotFoundError(),
            ApprovalRequestForbiddenError(),
            SimpleNamespace(committed=False, outcome=None),
        ):
            mock_decide = (
                AsyncMock(side_effect=exc_or_result)
                if isinstance(exc_or_result, Exception)
                else AsyncMock(return_value=exc_or_result)
            )
            store = AsyncMock()
            with (
                patch(
                    "app.services.bot.card_actions.load_card_action",
                    new=AsyncMock(return_value=action),
                ),
                patch("app.services.bot.card_actions.decide_ledger_card", new=mock_decide),
                patch("app.services.bot.card_actions.spend_card_action", new=AsyncMock()) as spend,
                patch("app.services.bot.card_actions.store_card", new=store),
            ):
                res = await perform_card_action("t1", _UID, ConversationSource.DISCORD)

            assert res.outcome is BotCardActionOutcome.ALREADY_DONE
            assert res.message == "This request was already decided."
            assert res.card is None
            spend.assert_awaited_once_with("t1")
            store.assert_not_awaited()

    async def test_failed_email_send_restores_claimed_button_with_ttl(self) -> None:
        action = SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com"],
            subject_line="Deck",
            body="Hi",
            draft_id="d-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject="x",
        )
        restore = AsyncMock(return_value=True)
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(action, 420)),
            ),
            patch(
                "app.services.bot.card_actions.restore_card_action",
                new=restore,
            ),
            patch(
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(return_value=GmailToolResult(successful=False, error="smtp down")),
            ),
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)

        assert res.outcome is BotCardActionOutcome.FAILED
        assert res.message == "Couldn't send the email. Try again, or send it from GAIA."
        assert res.card is None
        restore.assert_awaited_once_with("tok-send", action, 420)

        stored_card = BotCardEntry(
            tool_name="email_compose_data",
            data=[{"to": ["vee@vc.com"], BOT_ACTIONS_KEY: {"send": "tok-send"}}],
        )
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(action, 420)),
            ),
            patch(
                "app.services.bot.card_actions.restore_card_action",
                new=AsyncMock(return_value=False),
            ),
            patch(
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(return_value=GmailToolResult(successful=False, error="smtp down")),
            ),
            patch(
                "app.services.bot.card_actions.load_card",
                new=AsyncMock(return_value=stored_card),
            ),
            patch("app.services.bot.card_actions.settle_card", wraps=settle_card) as settle_spy,
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()) as store,
        ):
            unrestorable = await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)

        assert unrestorable.outcome is BotCardActionOutcome.FAILED
        assert unrestorable.message == "Couldn't send the email. Send it from GAIA instead."
        assert unrestorable.card == BotCardEntry(
            tool_name="email_compose_data",
            data=[{"to": ["vee@vc.com"], BOT_TAPPED_KEY: "tok-send"}],
        )
        settle_spy.assert_called_once_with(
            stored_card,
            "tok-send",
            CardActionKind.SEND_EMAIL,
            BotCardActionOutcome.EXPIRED,
            state_override=None,
        )
        store.assert_awaited_once_with("card-2", unrestorable.card)

    async def test_a_send_that_may_have_gone_out_keeps_the_button_spent(self) -> None:
        action = SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com"],
            subject_line="Deck",
            body="Hi",
            draft_id="d-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject="x",
        )
        stored_card = BotCardEntry(
            tool_name="email_compose_data",
            data=[{"to": ["vee@vc.com"], BOT_ACTIONS_KEY: {"send": "tok-send"}}],
        )
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(action, 420)),
            ),
            patch("app.services.bot.card_actions.restore_card_action", new=AsyncMock()) as restore,
            patch(
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(
                    return_value=GmailToolResult(
                        successful=False, error="read timeout", outcome_unknown=True
                    )
                ),
            ),
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ),
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()) as store,
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)

        restore.assert_not_awaited()
        assert res.outcome is BotCardActionOutcome.FAILED
        assert res.message == (
            "Couldn't confirm the email was sent. Check your Sent folder before sending it again."
        )
        assert res.card == BotCardEntry(
            tool_name="email_compose_data",
            data=[{"to": ["vee@vc.com"], BOT_TAPPED_KEY: "tok-send"}],
        )
        store.assert_awaited_once_with("card-2", res.card)

    async def test_send_claim_checks_kind_ownership_and_restores_on_exception(self) -> None:
        action = SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com"],
            subject_line="Deck",
            body="Hi",
            draft_id="d-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject="x",
        )
        wrong_claimed = action.model_copy(update={"user_id": "intruder"})
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(wrong_claimed, 100)),
            ),
            patch("app.services.bot.card_actions.send_draft", new=AsyncMock()) as send_mock,
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)
        assert res.outcome is BotCardActionOutcome.EXPIRED
        send_mock.assert_not_awaited()

        restore = AsyncMock()
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(action, 420)),
            ),
            patch("app.services.bot.card_actions.restore_card_action", new=restore),
            patch(
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
            pytest.raises(RuntimeError, match="boom"),
        ):
            await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)
        restore.assert_awaited_once_with("tok-send", action, 420)

    async def test_successful_draft_send_claims_atomically_and_settles(self) -> None:
        action = SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com", "bob@vc.com"],
            subject_line="Deck",
            body="Hi",
            draft_id="d-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject="x",
        )
        stored_card = BotCardEntry(
            tool_name="email_compose_data",
            data=[{"to": ["vee@vc.com", "bob@vc.com"], BOT_ACTIONS_KEY: {"send": "tok-send"}}],
        )
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(action, 600)),
            ) as claim,
            patch(
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(return_value=GmailToolResult(successful=True, error=None)),
            ) as draft_send_mock,
            patch("app.services.bot.card_actions.restore_card_action", new=AsyncMock()) as restore,
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ),
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()) as store,
            patch("app.services.bot.card_actions.log") as action_log,
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.SLACK)

        claim.assert_awaited_once_with("tok-send")
        draft_send_mock.assert_awaited_once_with(user_id=_UID, draft_id="d-1")
        restore.assert_not_awaited()
        store.assert_awaited_once()
        action_log.set_ns.assert_called_with("bot_card_action", outcome="done")
        assert res.outcome is BotCardActionOutcome.DONE
        assert res.message == "Email sent to vee@vc.com, bob@vc.com."
        assert res.card is not None
        assert res.card.data == [
            {"to": ["vee@vc.com", "bob@vc.com"], "sent": True, BOT_TAPPED_KEY: "tok-send"}
        ]

    async def test_successful_direct_email_send_forwards_all_recipients_and_thread(self) -> None:
        action = SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com", "bob@vc.com"],
            cc=["cc@vc.com"],
            bcc=["bcc@vc.com"],
            thread_id="thread-7",
            subject_line="Deck",
            body="Body text",
            draft_id=None,
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject="x",
        )
        stored_card = BotCardEntry(
            tool_name="email_compose_data",
            data=[{"to": ["vee@vc.com", "bob@vc.com"], BOT_ACTIONS_KEY: {"send": "tok-send"}}],
        )
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.claim_card_action",
                new=AsyncMock(return_value=(action, 600)),
            ),
            patch(
                "app.services.bot.card_actions.send_email",
                new=AsyncMock(return_value=GmailToolResult(successful=True)),
            ) as send_mock,
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ),
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()),
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)

        assert res.outcome is BotCardActionOutcome.DONE
        send_mock.assert_awaited_once_with(
            user_id=_UID,
            to="vee@vc.com",
            content=EmailContent(
                subject="Deck",
                body="Body text",
                extra_recipients=["bob@vc.com"],
                cc_list=["cc@vc.com"],
                bcc_list=["bcc@vc.com"],
            ),
            thread_id="thread-7",
        )

    @pytest.mark.parametrize("draft_id", ["d-1", None])
    async def test_concurrent_send_taps_send_only_once(self, draft_id: str | None) -> None:
        action = SendEmailCardAction(
            kind=CardActionKind.SEND_EMAIL,
            to=["vee@vc.com"],
            subject_line="Deck",
            body="Hi",
            draft_id=draft_id,
            user_id=_UID,
            conversation_id="c1",
            card_id="card-2",
            subject="x",
        )
        store_map: dict[str, _StoredCardAction] = {
            f"{BOT_CARD_ACTION_PREFIX}tok": _StoredCardAction(action=action)
        }

        async def fake_get(key: str, model: object) -> object:
            return store_map.get(key)

        async def fake_get_and_delete(key: str, model: object) -> object:
            return store_map.pop(key, None)

        async def fake_slow_send(**_: object) -> GmailToolResult:
            await asyncio.sleep(0)
            return GmailToolResult(successful=True)

        draft_sender = AsyncMock(side_effect=fake_slow_send)
        email_sender = AsyncMock(side_effect=fake_slow_send)
        with (
            patch("app.services.bot.card_action_store.redis_cache.get", side_effect=fake_get),
            patch(
                "app.services.bot.card_action_store.redis_cache.get_and_delete",
                side_effect=fake_get_and_delete,
            ),
            patch(
                "app.services.bot.card_action_store.redis_cache.ttl_seconds",
                new=AsyncMock(return_value=500),
            ),
            patch("app.services.bot.card_actions.send_draft", new=draft_sender),
            patch("app.services.bot.card_actions.send_email", new=email_sender),
            patch("app.services.bot.card_actions.load_card", new=AsyncMock(return_value=None)),
        ):
            r1, r2 = await asyncio.gather(
                perform_card_action("tok", _UID, ConversationSource.TELEGRAM),
                perform_card_action("tok", _UID, ConversationSource.TELEGRAM),
            )

        outcomes = {r1.outcome, r2.outcome}
        assert outcomes == {BotCardActionOutcome.DONE, BotCardActionOutcome.EXPIRED}
        if draft_id:
            assert draft_sender.await_count == 1
        else:
            assert email_sender.await_count == 1


class TestBotCardsEndpoints:
    async def test_prepare_card_route_authenticates_and_delegates(self) -> None:
        req = MagicMock()
        body = BotCardPrepareRequest(
            platform=ConversationSource.TELEGRAM,
            platform_user_id="tg-1",
            conversation_id="c1",
            tool_name="approval_request",
            data={"approval_id": "appr-1"},
        )
        linked = SimpleNamespace(user_id=_UID)
        prepared = BotCardEntry(
            tool_name="approval_request", data={"approval_id": "appr-1", "ok": True}
        )
        with (
            patch.object(endpoint, "require_bot_api_key", new=AsyncMock()) as key,
            patch.object(endpoint, "_require_valid_platform") as valid_plat,
            patch.object(
                endpoint, "_require_linked_bot_caller", new=AsyncMock(return_value=linked)
            ) as caller,
            patch.object(
                endpoint, "prepare_bot_card", new=AsyncMock(return_value=prepared)
            ) as prep,
            patch.object(endpoint, "log") as route_log,
        ):
            resp = await endpoint.prepare_card_route(req, body)

        key.assert_awaited_once_with(req)
        valid_plat.assert_called_once_with("telegram")
        caller.assert_awaited_once_with(req, "telegram", "tg-1")
        assert route_log.set.call_args_list[0].kwargs == {
            "operation": "prepare_bot_card",
            "platform": "telegram",
            "tool_name": "approval_request",
        }
        assert route_log.set.call_args_list[1].kwargs == {
            "user": {"id": _UID},
            "conversation_id": "c1",
        }
        prep.assert_awaited_once_with(
            "approval_request",
            {"approval_id": "appr-1"},
            BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
        )
        assert resp == BotCardPrepareResponse(
            tool_name="approval_request", data={"approval_id": "appr-1", "ok": True}
        )

    async def test_card_action_route_authenticates_and_delegates(self) -> None:
        req = MagicMock()
        body = BotCardActionRequest(
            platform=ConversationSource.SLACK,
            platform_user_id="U1",
            action_id="tok-1",
        )
        linked = SimpleNamespace(user_id=_UID)
        expected = BotCardActionResult(outcome=BotCardActionOutcome.DONE, message="Approved.")
        with (
            patch.object(endpoint, "require_bot_api_key", new=AsyncMock()) as key,
            patch.object(endpoint, "_require_valid_platform") as valid_plat,
            patch.object(
                endpoint, "_require_linked_bot_caller", new=AsyncMock(return_value=linked)
            ) as caller,
            patch.object(
                endpoint, "perform_card_action", new=AsyncMock(return_value=expected)
            ) as perform,
            patch.object(endpoint, "log") as route_log,
        ):
            resp = await endpoint.card_action_route(req, body)

        key.assert_awaited_once_with(req)
        valid_plat.assert_called_once_with("slack")
        caller.assert_awaited_once_with(req, "slack", "U1")
        assert route_log.set.call_args_list[0].kwargs == {
            "operation": "perform_bot_card_action",
            "platform": "slack",
        }
        assert route_log.set.call_args_list[1].kwargs == {"user": {"id": _UID}}
        perform.assert_awaited_once_with("tok-1", _UID, ConversationSource.SLACK)
        assert resp == expected


class TestCardActionStore:
    async def test_mint_load_claim_restore_and_spend_action_via_redis_cache(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.APPROVE,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="Send brief",
        )
        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.set",
                new=AsyncMock(return_value=True),
            ) as set_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.get",
                new=AsyncMock(return_value=_StoredCardAction(action=action)),
            ) as get_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.ttl_seconds",
                new=AsyncMock(return_value=321),
            ) as ttl_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.get_and_delete",
                new=AsyncMock(return_value=_StoredCardAction(action=action)),
            ) as get_del_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.delete", new=AsyncMock()
            ) as del_mock,
        ):
            token = await mint_card_action(action)
            assert token is not None and len(token) == 16
            loaded = await load_card_action(token)
            claimed, ttl = await claim_card_action(token)
            await restore_card_action(token, action, ttl)
            await spend_card_action(token)

        key = f"{BOT_CARD_ACTION_PREFIX}{token}"
        assert set_mock.await_args_list[0].args == (key, _StoredCardAction(action=action))
        assert set_mock.await_args_list[0].kwargs == {
            "ttl": BOT_CARD_ACTION_TTL,
            "model": _StoredCardAction,
        }
        get_mock.assert_awaited_once_with(key, _StoredCardAction)
        ttl_mock.assert_awaited_once_with(key)
        get_del_mock.assert_awaited_once_with(key, _StoredCardAction)
        assert (claimed, ttl) == (action, 321)
        assert set_mock.await_args_list[1].args == (key, _StoredCardAction(action=action))
        assert set_mock.await_args_list[1].kwargs == {"ttl": 321, "model": _StoredCardAction}
        del_mock.assert_awaited_once_with(key)
        assert loaded == action

    async def test_claim_and_restore_handle_missing_or_expired_ttl(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.APPROVE,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="Send brief",
        )
        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.ttl_seconds",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.bot.card_action_store.redis_cache.get_and_delete",
                new=AsyncMock(return_value=None),
            ),
        ):
            assert await claim_card_action("tok-missing") == (None, 0)

        for non_positive in (0, -1, None):
            with (
                patch(
                    "app.services.bot.card_action_store.redis_cache.ttl_seconds",
                    new=AsyncMock(return_value=non_positive),
                ),
                patch(
                    "app.services.bot.card_action_store.redis_cache.get_and_delete",
                    new=AsyncMock(return_value=_StoredCardAction(action=action)),
                ),
            ):
                claimed, ttl = await claim_card_action("tok-exp")
                assert (claimed, ttl) == (action, BOT_CARD_ACTION_TTL)

        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.ttl_seconds",
                new=AsyncMock(return_value=1),
            ),
            patch(
                "app.services.bot.card_action_store.redis_cache.get_and_delete",
                new=AsyncMock(return_value=_StoredCardAction(action=action)),
            ),
        ):
            assert await claim_card_action("tok-1s") == (action, 1)

        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.set",
                new=AsyncMock(side_effect=[True, True, False]),
            ) as set_mock,
            patch("app.services.bot.card_action_store.log") as store_log,
        ):
            assert await restore_card_action("tok-1", action, 1) is True
            assert await restore_card_action("tok-0", action, 0) is True
            assert await restore_card_action("tok-fail", action, 10) is False
        assert set_mock.await_args_list[0].kwargs == {"ttl": 1, "model": _StoredCardAction}
        assert set_mock.await_args_list[1].kwargs == {
            "ttl": BOT_CARD_ACTION_TTL,
            "model": _StoredCardAction,
        }
        store_log.warning.assert_called_once_with(
            f"{LogTag.API} Could not restore failed bot card action; retry unavailable"
        )

    async def test_mint_returns_none_when_redis_unavailable(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.DENY,
            approval_id="appr-1",
            user_id=_UID,
            conversation_id=None,
            card_id="card-1",
            subject="Send brief",
        )
        with patch(
            "app.services.bot.card_action_store.redis_cache.set",
            new=AsyncMock(return_value=False),
        ):
            assert await mint_card_action(action) is None

    async def test_store_and_load_card_snapshot(self) -> None:
        assert len(new_card_id()) == 16
        entry = BotCardEntry(tool_name="approval_request", data={"approval_id": "appr-1"})
        key = f"{BOT_CARD_PREFIX}card-1"
        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.set",
                new=AsyncMock(return_value=True),
            ) as set_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.get",
                new=AsyncMock(return_value=_StoredCard(entry=entry)),
            ) as get_mock,
        ):
            await store_card("card-1", entry)
            loaded = await load_card("card-1")

        set_mock.assert_awaited_once_with(
            key, _StoredCard(entry=entry), ttl=BOT_CARD_ACTION_TTL, model=_StoredCard
        )
        get_mock.assert_awaited_once_with(key, _StoredCard)
        assert loaded == entry

        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.set",
                new=AsyncMock(return_value=False),
            ),
            patch("app.services.bot.card_action_store.log") as store_log,
        ):
            await store_card("card-1", entry)
        store_log.warning.assert_called_once_with(
            f"{LogTag.API} Bot card not stored; a tap will not redraw it"
        )
