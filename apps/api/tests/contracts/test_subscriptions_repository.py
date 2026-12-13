"""Contract tests for SubscriptionsRepository (global, identity = Mongo _id)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.repositories.subscriptions import SubscriptionsRepository
from app.models.payment_models import SubscriptionDocument, SubscriptionUpdate

EVENT_AT = datetime(2026, 5, 1, tzinfo=UTC)


def _sub(**overrides: object) -> SubscriptionDocument:
    now = datetime.now(UTC)
    data: dict[str, object] = {
        "dodo_subscription_id": "sub1",
        "user_id": "u1",
        "product_id": "prod1",
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }
    data.update(overrides)
    return SubscriptionDocument.model_validate(data)


@pytest.fixture
def repo(raw_collection) -> SubscriptionsRepository:
    return SubscriptionsRepository()


class TestSubscriptionsRepository:
    async def test_create_and_get_by_dodo_id(self, repo):
        created = await repo.create(_sub(dodo_subscription_id="sub-x"))
        assert isinstance(created.id, str) and created.id
        got = await repo.get_by_dodo_id("sub-x")
        assert got is not None and got.dodo_subscription_id == "sub-x"
        assert await repo.get_by_dodo_id("missing") is None

    async def test_get_active_for_user_ignores_non_active(self, repo):
        await repo.create(_sub(user_id="u", dodo_subscription_id="a", status="active"))
        await repo.create(_sub(user_id="u", dodo_subscription_id="b", status="cancelled"))
        active = await repo.get_active_for_user("u")
        assert active is not None and active.dodo_subscription_id == "a"
        assert await repo.get_active_for_user("someone-else") is None

    async def test_active_user_ids_are_each_paying_user_once(self, repo):
        await repo.create(_sub(user_id="pays-twice", dodo_subscription_id="p1"))
        await repo.create(_sub(user_id="pays-twice", dodo_subscription_id="p2"))
        await repo.create(_sub(user_id="lapsed", dodo_subscription_id="p3", status="cancelled"))

        ids = await repo.active_user_ids()

        assert ids.count("pays-twice") == 1
        assert "lapsed" not in ids

    async def test_get_latest_active_for_user(self, repo):
        await repo.create(
            _sub(
                user_id="u", dodo_subscription_id="old", created_at=datetime(2026, 1, 1, tzinfo=UTC)
            )
        )
        await repo.create(
            _sub(
                user_id="u", dodo_subscription_id="new", created_at=datetime(2026, 2, 1, tzinfo=UTC)
            )
        )
        latest = await repo.get_latest_active_for_user("u")
        assert latest is not None and latest.dodo_subscription_id == "new"

    async def test_get_latest_for_user_takes_the_newest_in_any_status(self, repo):
        await repo.create(
            _sub(
                user_id="u",
                dodo_subscription_id="old-active",
                status="active",
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        await repo.create(
            _sub(
                user_id="u",
                dodo_subscription_id="new-held",
                status="on_hold",
                created_at=datetime(2026, 2, 1, tzinfo=UTC),
            )
        )
        await repo.create(
            _sub(
                user_id="other",
                dodo_subscription_id="other-newest",
                status="active",
                created_at=datetime(2026, 3, 1, tzinfo=UTC),
            )
        )

        latest = await repo.get_latest_for_user("u")

        assert latest is not None and latest.dodo_subscription_id == "new-held"
        assert latest.status == "on_hold"
        assert await repo.get_latest_for_user("never-paid") is None

    async def test_has_any_for_user_ignores_status_and_scopes_to_the_user(self, repo):
        await repo.create(_sub(user_id="lapsed", dodo_subscription_id="s", status="cancelled"))
        assert await repo.has_any_for_user("lapsed") is True
        assert await repo.has_any_for_user("never-paid") is False

    async def test_apply_update_by_dodo_id_sets_status_and_stamps_updated_at(self, repo):
        created = await repo.create(_sub(dodo_subscription_id="s", status="active"))
        matched = await repo.apply_update_by_dodo_id(
            "s", SubscriptionUpdate(status="cancelled"), if_not_newer_than=EVENT_AT
        )
        assert matched is True
        got = await repo.get_by_dodo_id("s")
        assert got is not None and got.status == "cancelled"
        assert got.updated_at is not None and got.updated_at >= created.updated_at
        assert (
            await repo.apply_update_by_dodo_id(
                "missing", SubscriptionUpdate(status="x"), if_not_newer_than=EVENT_AT
            )
            is False
        )
        assert (
            await repo.apply_update_by_dodo_id(
                "s", SubscriptionUpdate(), if_not_newer_than=EVENT_AT
            )
            is False
        )  # empty patch → no-op

    async def test_apply_update_by_dodo_id_refuses_a_row_carrying_a_newer_event(self, repo):
        """The guard is the filter, not a check the caller is trusted to repeat."""
        await repo.create(_sub(dodo_subscription_id="s", status="expired", last_event_at=EVENT_AT))

        refused = await repo.apply_update_by_dodo_id(
            "s",
            SubscriptionUpdate(status="active", last_event_at=EVENT_AT - timedelta(days=1)),
            if_not_newer_than=EVENT_AT - timedelta(days=1),
        )

        assert refused is False
        got = await repo.get_by_dodo_id("s")
        assert got is not None and got.status == "expired"

    async def test_extra_billing_fields_preserved(self, repo):
        await repo.create(
            _sub(dodo_subscription_id="s", next_billing_date="2026-03-01", quantity=2)
        )
        got = await repo.get_by_dodo_id("s")
        assert got is not None
        dump = got.model_dump()
        assert dump["next_billing_date"] == "2026-03-01" and dump["quantity"] == 2
