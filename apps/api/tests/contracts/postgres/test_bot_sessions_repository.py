"""BotSessionsRepository on real Postgres: the atomic session claim, the repair finders, the delivery cursor.

The UNIQUE session_key is what makes the claim atomic. A session's delivery is composed from its
delivery columns and its owed-reaction rows, so every cursor write is read back through the one
document a bot follower reads.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import uuid

import pytest
from tests.helpers import ensure_postgres_conversation

from app.db import postgresql
from app.db.repositories.bot_sessions import BotSessionsRepository
from app.models.bot_models import BotDelivery, MessageReaction, OwedReaction, PartialReply
from app.utils.errors import AppError

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = BotSessionsRepository()
SEEN_AT = datetime(2026, 8, 16, 9, 23, tzinfo=UTC)
OWED_AT = datetime(2026, 8, 16, 9, 30, tzinfo=UTC)
THUMBS = MessageReaction(message_id="m1", emoji="+1")
OWNER = "6acc0dac0cc0a00000000301"


async def _conversation() -> str:
    """Insert a conversation a session can name."""
    conversation_id = str(uuid.uuid4())
    await ensure_postgres_conversation(
        await postgresql.get_postgresql_engine(), conversation_id, OWNER
    )
    return conversation_id


async def _claim(
    session_key: str,
    *,
    platform: str = "telegram",
    platform_user_id: str = "u1",
    channel_id: str | None = None,
    conversation_id: str | None = None,
) -> str:
    session = await repo.claim_session(
        session_key=session_key,
        platform=platform,
        platform_user_id=platform_user_id,
        channel_id=channel_id,
        candidate_conversation_id=conversation_id or await _conversation(),
    )
    assert session.conversation_id is not None
    return session.conversation_id


def _key(platform: str = "telegram") -> str:
    return f"{platform}:{uuid.uuid4().hex}:dm"


class TestClaim:
    async def test_the_first_claim_creates_with_the_candidate_and_stamps_its_time(self) -> None:
        key, candidate = _key(), await _conversation()

        session = await repo.claim_session(
            session_key=key,
            platform="discord",
            platform_user_id="u1",
            channel_id=None,
            candidate_conversation_id=candidate,
        )

        assert (session.session_key, session.conversation_id, session.channel_id) == (
            key,
            candidate,
            None,
        )
        assert session.created_at is not None and session.created_at == session.updated_at
        assert session.delivery is None

    async def test_racing_claims_share_one_conversation(self) -> None:
        key = _key("slack")

        conversations = await asyncio.gather(*(_claim(key, platform="slack") for _ in range(5)))

        assert len(set(conversations)) == 1

    async def test_a_later_claim_keeps_the_conversation_and_moves_the_last_use(self) -> None:
        key = _key()
        first = await repo.claim_session(
            session_key=key,
            platform="telegram",
            platform_user_id="u1",
            channel_id=None,
            candidate_conversation_id=await _conversation(),
        )

        again = await repo.claim_session(
            session_key=key,
            platform="telegram",
            platform_user_id="u1",
            channel_id=None,
            candidate_conversation_id=await _conversation(),
        )

        assert again.conversation_id == first.conversation_id
        assert again.created_at == first.created_at
        assert again.updated_at is not None and first.updated_at is not None
        assert again.updated_at > first.updated_at

    async def test_a_claim_that_returns_no_row_raises_instead_of_inventing_a_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def no_row(_statement: object) -> None:
            return None

        monkeypatch.setattr(repo, "_one", no_row)

        with pytest.raises(AppError, match="^bot session upsert returned no row$"):
            await repo.claim_session(
                session_key=_key(),
                platform="telegram",
                platform_user_id="u1",
                channel_id=None,
                candidate_conversation_id=await _conversation(),
            )

    async def test_reads_never_mint_a_session(self) -> None:
        key = _key()
        assert await repo.get_by_session_key(key) is None

        conversation_id = await _claim(key)

        found = await repo.get_by_session_key(key)
        assert found is not None and found.conversation_id == conversation_id
        by_conversation = await repo.get_by_conversation_id(conversation_id)
        assert by_conversation is not None and by_conversation.session_key == key

    async def test_delete_by_session_key_reports_the_count(self) -> None:
        key = _key()
        await _claim(key)

        assert await repo.delete_by_session_key(key) == 1
        assert await repo.delete_by_session_key(key) == 0
        assert await repo.get_by_session_key(key) is None


class TestLegacyDmSessionRepair:
    async def test_it_finds_legacy_keys_and_ignores_a_channel_containing_dm(self) -> None:
        user = uuid.uuid4().hex
        legacy = f"telegram:{user}:dm"
        await _claim(legacy, platform_user_id=user)
        await _claim(f"slack:{user}:Cdm123", platform="slack", platform_user_id=user)

        found = await repo.list_legacy_dm_sessions()

        assert [s.session_key for s in found] == [legacy]

    async def test_a_platform_filter_narrows_the_result(self) -> None:
        user = uuid.uuid4().hex
        await _claim(f"telegram:{user}:dm", platform_user_id=user)
        await _claim(f"discord:{user}:dm", platform="discord", platform_user_id=user)

        found = await repo.list_legacy_dm_sessions(platform="discord")

        assert {s.platform for s in found} == {"discord"}

    async def test_rename_moves_the_row_and_keeps_its_conversation(self) -> None:
        user = uuid.uuid4().hex
        legacy, canonical = f"telegram:{user}:dm", f"telegram:{user}:{user}"
        conversation_id = await _claim(legacy, platform_user_id=user)

        assert await repo.rename_session_key(
            session_key=legacy, new_session_key=canonical, channel_id=user
        )

        assert await repo.get_by_session_key(legacy) is None
        moved = await repo.get_by_session_key(canonical)
        assert moved is not None
        assert (moved.conversation_id, moved.channel_id) == (conversation_id, user)

    async def test_rename_leaves_every_other_session_alone(self) -> None:
        user, other = uuid.uuid4().hex, uuid.uuid4().hex
        legacy = f"telegram:{user}:dm"
        await _claim(legacy, platform_user_id=user)
        bystander = f"telegram:{other}:dm"
        await _claim(bystander, platform_user_id=other)

        await repo.rename_session_key(
            session_key=legacy, new_session_key=f"telegram:{user}:{user}", channel_id=user
        )

        kept = await repo.get_by_session_key(bystander)
        assert kept is not None and kept.channel_id is None

    async def test_rename_and_repoint_report_a_key_that_matched_nothing(self) -> None:
        user = uuid.uuid4().hex
        assert not await repo.rename_session_key(
            session_key=f"telegram:{user}:dm",
            new_session_key=f"telegram:{user}:{user}",
            channel_id=user,
        )
        assert not await repo.repoint_conversation(
            session_key=f"telegram:{user}:{user}", conversation_id=await _conversation()
        )

    async def test_repoint_swaps_the_conversation_and_forgets_what_was_owed(self) -> None:
        key = _key()
        old = await _claim(key)
        await repo.owe_reaction(
            old, seq=4, reaction=OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT)
        )
        winner = await _conversation()

        assert await repo.repoint_conversation(session_key=key, conversation_id=winner)

        row = await repo.get_by_session_key(key)
        assert row is not None
        assert (row.conversation_id, row.delivery) == (winner, None)

    async def test_repoint_touches_only_the_named_session(self) -> None:
        key, bystander_key = _key(), _key()
        await _claim(key)
        bystander = await _claim(bystander_key)
        await repo.owe_reaction(
            bystander, seq=2, reaction=OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT)
        )
        winner = await _conversation()

        await repo.repoint_conversation(session_key=key, conversation_id=winner)

        kept = await repo.get_by_session_key(bystander_key)
        assert kept is not None and kept.conversation_id == bystander
        assert kept.delivery == BotDelivery(
            delivered_seq=1,
            owed_seq=0,
            owed_reactions=[OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT)],
        )

    async def test_repoint_drops_the_reactions_the_session_owed(self) -> None:
        key = _key()
        old = await _claim(key)
        await repo.owe_reaction(
            old, seq=4, reaction=OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT)
        )

        fresh = await _conversation()
        await repo.repoint_conversation(session_key=key, conversation_id=fresh)

        assert await repo.list_owed("telegram", 10) == []


class TestDeleteAndList:
    async def test_it_deletes_the_dm_and_channel_sessions_of_that_account_only(self) -> None:
        user, other = uuid.uuid4().hex, uuid.uuid4().hex
        await _claim(f"telegram:{user}:{user}", platform_user_id=user)
        await _claim(f"telegram:{user}:-100group", platform_user_id=user, channel_id="-100group")
        await _claim(f"telegram:{other}:{other}", platform_user_id=other)
        await _claim(f"discord:{user}:{user}", platform="discord", platform_user_id=user)

        deleted = await repo.delete_for_platform_user(platform="telegram", platform_user_id=user)

        assert deleted == 2
        left = {(s.platform, s.platform_user_id) for s in await repo.list_sessions()}
        assert left == {("telegram", other), ("discord", user)}
        assert await repo.delete_for_platform_user(platform="slack", platform_user_id="x") == 0

    async def test_it_lists_every_session_or_one_platforms(self) -> None:
        user = uuid.uuid4().hex
        for platform in ("telegram", "slack"):
            await _claim(f"{platform}:{user}:{user}", platform=platform, platform_user_id=user)

        assert {s.platform for s in await repo.list_sessions()} == {"telegram", "slack"}
        assert {s.platform for s in await repo.list_sessions(platform="slack")} == {"slack"}


class TestDeliveryCursor:
    async def test_the_first_owed_entry_starts_the_cursor_just_before_it(self) -> None:
        conversation_id = await _claim(_key())

        owed = await repo.owe_delivery(conversation_id, first_seq=5, last_seq=7)
        again = await repo.owe_delivery(conversation_id, first_seq=6, last_seq=6)

        assert owed is not None and owed.delivery == BotDelivery(delivered_seq=4, owed_seq=7)
        assert again is not None and again.delivery == BotDelivery(delivered_seq=4, owed_seq=7)
        assert again.delivery.owes

    async def test_a_non_bot_conversation_owes_nothing(self) -> None:
        assert await repo.owe_delivery(str(uuid.uuid4()), first_seq=1, last_seq=1) is None
        reaction = OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT)
        assert await repo.owe_reaction(str(uuid.uuid4()), seq=1, reaction=reaction) is None

    async def test_a_reaction_is_owed_once_and_settled_by_whoever_placed_it(self) -> None:
        conversation_id = await _claim(_key())
        reaction = OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT)

        await repo.owe_reaction(conversation_id, seq=4, reaction=reaction)
        owed = await repo.owe_reaction(conversation_id, seq=4, reaction=reaction)

        assert owed is not None and owed.delivery is not None
        assert owed.delivery.delivered_seq == 3
        assert owed.delivery.reactions_to_place == [THUMBS]
        assert [s.conversation_id for s in await repo.list_owed("telegram", 10)] == [
            conversation_id
        ]

        # A report behind the cursor moves nothing, yet settles what it placed.
        await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=5, partial_reply=None
        )
        behind = await repo.record_delivered(
            conversation_id,
            platform="telegram",
            delivered_seq=4,
            partial_reply=None,
            placed_reactions=[THUMBS],
        )

        assert behind is False
        settled = await repo.get_by_conversation_id(conversation_id)
        assert settled is not None and settled.delivery is not None
        assert settled.delivery == BotDelivery(delivered_seq=5, owed_seq=0)
        assert await repo.list_owed("telegram", 10) == []

    async def test_a_partial_reply_is_held_until_the_next_report_clears_it(self) -> None:
        conversation_id = await _claim(_key())
        await repo.owe_delivery(conversation_id, first_seq=1, last_seq=2)
        partial = PartialReply(reply_id="r1", bubbles=1, open_message_ids=["p1"])

        assert await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=1, partial_reply=partial
        )
        held = await repo.get_by_conversation_id(conversation_id)
        assert held is not None and held.delivery is not None
        assert held.delivery.partial_reply == partial

        assert await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=2, partial_reply=None
        )
        done = await repo.get_by_conversation_id(conversation_id)
        assert done is not None and done.delivery == BotDelivery(delivered_seq=2, owed_seq=2)
        assert not done.delivery.owes

    async def test_a_report_for_a_session_never_owed_starts_its_cursor(self) -> None:
        conversation_id = await _claim(_key())

        assert await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=3, partial_reply=None
        )

        session = await repo.get_by_conversation_id(conversation_id)
        assert session is not None and session.delivery == BotDelivery(delivered_seq=3)

    async def test_old_reactions_drop_per_platform_counting_sessions(self) -> None:
        telegram = [await _claim(_key()) for _ in range(2)]
        slack = await _claim(_key("slack"), platform="slack")
        old = OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT - timedelta(days=2))
        for conversation_id in (*telegram, slack):
            await repo.owe_reaction(conversation_id, seq=1, reaction=old)

        assert await repo.drop_owed_reactions_before("telegram", OWED_AT) == 2

        assert await repo.list_owed("telegram", 10) == []
        assert [s.conversation_id for s in await repo.list_owed("slack", 10)] == [slack]

    async def test_a_later_owed_entry_advances_the_newest_logged_seq(self) -> None:
        conversation_id = await _claim(_key())
        await repo.owe_delivery(conversation_id, first_seq=1, last_seq=2)

        advanced = await repo.owe_delivery(conversation_id, first_seq=3, last_seq=9)

        assert advanced is not None and advanced.delivery == BotDelivery(
            delivered_seq=0, owed_seq=9
        )

    async def test_owing_one_conversation_leaves_every_other_cursor_alone(self) -> None:
        mine, bystander = await _claim(_key()), await _claim(_key())
        await repo.owe_delivery(bystander, first_seq=1, last_seq=2)

        await repo.owe_delivery(mine, first_seq=4, last_seq=9)

        kept = await repo.get_by_conversation_id(bystander)
        assert kept is not None and kept.delivery == BotDelivery(delivered_seq=0, owed_seq=2)

    async def test_a_placed_reaction_settles_only_its_own_session_and_message(self) -> None:
        mine, other = await _claim(_key()), await _claim(_key())
        second = MessageReaction(message_id="m2", emoji="+1")
        for conversation_id in (mine, other):
            for reaction in (THUMBS, second):
                await repo.owe_reaction(
                    conversation_id,
                    seq=1,
                    reaction=OwedReaction(**reaction.model_dump(), owed_at=OWED_AT),
                )

        await repo.record_delivered(
            mine,
            platform="telegram",
            delivered_seq=1,
            partial_reply=None,
            placed_reactions=[THUMBS],
        )

        left = await repo.get_by_conversation_id(mine)
        untouched = await repo.get_by_conversation_id(other)
        assert left is not None and left.delivery is not None
        assert left.delivery.reactions_to_place == [second]
        assert untouched is not None and untouched.delivery is not None
        assert sorted(r.message_id for r in untouched.delivery.reactions_to_place) == ["m1", "m2"]

    async def test_a_report_at_the_cursor_is_accepted_and_one_behind_is_refused(self) -> None:
        conversation_id = await _claim(_key())
        await repo.owe_delivery(conversation_id, first_seq=1, last_seq=5)
        partial = PartialReply(reply_id="r1", bubbles=1, open_message_ids=["p1"])
        await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=3, partial_reply=None
        )

        assert await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=3, partial_reply=partial
        )
        assert not await repo.record_delivered(
            conversation_id, platform="telegram", delivered_seq=2, partial_reply=None
        )

        held = await repo.get_by_conversation_id(conversation_id)
        assert held is not None and held.delivery is not None
        assert (held.delivery.delivered_seq, held.delivery.partial_reply) == (3, partial)

    async def test_a_report_for_another_platform_moves_nothing(self) -> None:
        conversation_id = await _claim(_key())

        assert not await repo.record_delivered(
            conversation_id, platform="slack", delivered_seq=3, partial_reply=None
        )

    async def test_a_reaction_owed_exactly_at_the_cutoff_is_kept(self) -> None:
        conversation_id = await _claim(_key())
        await repo.owe_reaction(
            conversation_id,
            seq=1,
            reaction=OwedReaction(**THUMBS.model_dump(), owed_at=OWED_AT),
        )

        assert await repo.drop_owed_reactions_before("telegram", OWED_AT) == 0
        assert (
            await repo.drop_owed_reactions_before("telegram", OWED_AT + timedelta(seconds=1)) == 1
        )

    async def test_it_lists_the_sessions_still_owed_entries_in_id_order_up_to_the_limit(
        self,
    ) -> None:
        owing = [await _claim(_key()) for _ in range(3)]
        caught_up = await _claim(_key())
        untouched = await _claim(_key())
        for conversation_id in owing:
            await repo.owe_delivery(conversation_id, first_seq=1, last_seq=2)
        await repo.owe_delivery(caught_up, first_seq=1, last_seq=2)
        await repo.record_delivered(
            caught_up, platform="telegram", delivered_seq=2, partial_reply=None
        )

        listed = await repo.list_owed("telegram", 10)
        capped = await repo.list_owed("telegram", 2)

        ids = [session.id for session in listed]
        assert ids == sorted(ids)
        assert {s.conversation_id for s in listed} == set(owing)
        assert untouched not in {s.conversation_id for s in listed}
        assert [s.id for s in capped] == ids[:2]
