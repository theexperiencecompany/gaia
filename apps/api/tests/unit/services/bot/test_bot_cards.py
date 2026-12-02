"""Unit tests for bot card preparation, interactive actions, settling, and endpoints."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.endpoints import bot_cards as endpoint
from app.constants.auth import CONNECT_LINK_TTL_MINUTES
from app.constants.chat import ConversationSource
from app.constants.integrations import MANAGED_BY_MCP
from app.schemas.bot_cards import (
    BotCardActionOutcome,
    BotCardActionRequest,
    BotCardActionResult,
    BotCardEntry,
    BotCardPrepareRequest,
    BotCardPrepareResponse,
)
from app.services.bot.card_action_store import (
    ApprovalCardAction,
    CardActionKind,
    SendEmailCardAction,
    load_card,
    load_card_action,
    mint_card_action,
    spend_card_action,
    store_card,
)
from app.services.bot.card_actions import perform_card_action
from app.services.bot.card_buttons import BOT_ACTIONS_KEY, BOT_TAPPED_KEY
from app.services.bot.card_settle import settle_card
from app.services.bot.cards import BotCardPrepareContext, prepare_bot_card
from app.services.hil.errors import ApprovalRequestNotFoundError

pytestmark = pytest.mark.unit

_UID = "507f1f77bcf86cd799439011"


class TestPrepareBotCard:
    async def test_mints_connect_link_for_integration_connection_required(self) -> None:
        with (
            patch(
                "app.services.bot.cards.IntegrationResolver.resolve",
                new=AsyncMock(return_value=None),
            ),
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

        mint.assert_awaited_once_with(_UID, "posthog", "acct-1")
        assert entry.data == {
            "integration_id": "posthog",
            "reconnect_account": {"id": "acct-1"},
            "connect_url": "https://gaia.test/connect/abc",
            "connect_url_valid_minutes": CONNECT_LINK_TTL_MINUTES,
        }

    async def test_marks_needs_api_key_for_mcp_bearer_integration(self) -> None:
        resolved = SimpleNamespace(managed_by=MANAGED_BY_MCP, auth_type="bearer")
        with (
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
        assert str(entry.data["connect_url"]).endswith("/integrations")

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
        store.assert_awaited_once()
        first_action = minted.await_args_list[0].args[0]
        assert isinstance(first_action, ApprovalCardAction)
        assert first_action.approval_id == "appr-1"
        assert "Send fundraising brief" in first_action.subject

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
        with (
            patch("app.services.bot.cards.new_card_id", return_value="card-2"),
            patch("app.services.bot.card_buttons.mint_card_action", new=minted),
            patch("app.services.bot.cards.store_card", new=store),
        ):
            entry = await prepare_bot_card(
                "email_compose_data",
                [{"to": ["vee@vc.com"], "subject": "Deck", "body": "Hi", "draft_id": "d-1"}],
                BotCardPrepareContext(user_id=_UID, conversation_id="c1"),
            )

        assert isinstance(entry.data, list)
        assert isinstance(entry.data[0], dict)
        assert entry.data[0][BOT_ACTIONS_KEY] == {"send": "tok-send"}
        sent_action = minted.await_args_list[0].args[0]
        assert isinstance(sent_action, SendEmailCardAction)
        assert sent_action.draft_id == "d-1"
        store.assert_awaited_once()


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
        assert isinstance(settled.data, dict)
        assert settled.data["status"] == "denied"
        assert settled.data[BOT_TAPPED_KEY] == "t1"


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
            ),
            patch("app.services.bot.card_actions.store_card", new=store),
        ):
            res = await perform_card_action("t1", _UID, ConversationSource.TELEGRAM)

        decide.assert_awaited_once()
        spend.assert_awaited_once_with("t1")
        store.assert_awaited_once()
        assert res.outcome is BotCardActionOutcome.DONE
        assert res.card is not None
        assert isinstance(res.card.data, dict)
        assert res.card.data["status"] == "approved"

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
        assert res.card is not None
        assert isinstance(res.card.data, dict)
        assert res.card.data["status"] == "denied"

    async def test_missing_approval_maps_to_already_done(self) -> None:
        action = ApprovalCardAction(
            kind=CardActionKind.DENY,
            approval_id="appr-missing",
            user_id=_UID,
            conversation_id="c1",
            card_id="card-1",
            subject="x",
        )
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.decide_ledger_card",
                new=AsyncMock(side_effect=ApprovalRequestNotFoundError()),
            ),
            patch("app.services.bot.card_actions.spend_card_action", new=AsyncMock()),
            patch("app.services.bot.card_actions.load_card", new=AsyncMock(return_value=None)),
        ):
            res = await perform_card_action("t1", _UID, ConversationSource.DISCORD)

        assert res.outcome is BotCardActionOutcome.ALREADY_DONE

    async def test_failed_email_send_keeps_button_unspent(self) -> None:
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
        spend = AsyncMock()
        with (
            patch(
                "app.services.bot.card_actions.load_card_action", new=AsyncMock(return_value=action)
            ),
            patch(
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(return_value=SimpleNamespace(successful=False, error="smtp down")),
            ),
            patch("app.services.bot.card_actions.spend_card_action", new=spend),
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.TELEGRAM)

        assert res.outcome is BotCardActionOutcome.FAILED
        spend.assert_not_awaited()

    async def test_successful_draft_send_spends_and_captures_analytics(self) -> None:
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
                "app.services.bot.card_actions.send_draft",
                new=AsyncMock(return_value=SimpleNamespace(successful=True, error=None)),
            ),
            patch("app.services.bot.card_actions.capture") as cap,
            patch("app.services.bot.card_actions.spend_card_action", new=AsyncMock()) as spend,
            patch(
                "app.services.bot.card_actions.load_card", new=AsyncMock(return_value=stored_card)
            ),
            patch("app.services.bot.card_actions.store_card", new=AsyncMock()),
        ):
            res = await perform_card_action("tok-send", _UID, ConversationSource.SLACK)

        assert res.outcome is BotCardActionOutcome.DONE
        spend.assert_awaited_once_with("tok-send")
        cap.assert_called_once()
        assert res.card is not None
        assert isinstance(res.card.data, list)
        assert isinstance(res.card.data[0], dict)
        assert res.card.data[0]["sent"] is True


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
            ),
            patch.object(
                endpoint, "prepare_bot_card", new=AsyncMock(return_value=prepared)
            ) as prep,
        ):
            resp = await endpoint.prepare_card_route(req, body)

        key.assert_awaited_once_with(req)
        valid_plat.assert_called_once_with("telegram")
        prep.assert_awaited_once()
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
            ),
            patch.object(
                endpoint, "perform_card_action", new=AsyncMock(return_value=expected)
            ) as perform,
        ):
            resp = await endpoint.card_action_route(req, body)

        key.assert_awaited_once_with(req)
        valid_plat.assert_called_once_with("slack")
        perform.assert_awaited_once_with("tok-1", _UID, ConversationSource.SLACK)
        assert resp == expected


class TestCardActionStore:
    async def test_mint_load_and_spend_action_via_redis_cache(self) -> None:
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
                new=AsyncMock(return_value=SimpleNamespace(action=action)),
            ) as get_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.delete", new=AsyncMock()
            ) as del_mock,
        ):
            token = await mint_card_action(action)
            assert token is not None
            loaded = await load_card_action(token)
            await spend_card_action(token)

        set_mock.assert_awaited_once()
        get_mock.assert_awaited_once()
        del_mock.assert_awaited_once()
        assert loaded == action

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
        entry = BotCardEntry(tool_name="approval_request", data={"approval_id": "appr-1"})
        with (
            patch(
                "app.services.bot.card_action_store.redis_cache.set",
                new=AsyncMock(return_value=True),
            ) as set_mock,
            patch(
                "app.services.bot.card_action_store.redis_cache.get",
                new=AsyncMock(return_value=SimpleNamespace(entry=entry)),
            ) as get_mock,
        ):
            await store_card("card-1", entry)
            loaded = await load_card("card-1")

        set_mock.assert_awaited_once()
        get_mock.assert_awaited_once()
        assert loaded == entry
