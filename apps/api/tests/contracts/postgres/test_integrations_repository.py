"""IntegrationsRepository on real Postgres: the catalogue row, its stored tools, and the creator join."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import uuid

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser, await_lock_wait

from app.config.oauth_config import get_integration_by_id
from app.constants.db import INTEGRATION_SLUG_LOCK_CLASS, INTEGRATION_TOOLS_LOCK_CLASS
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.integrations import IntegrationsRepository
from app.db.repositories.postgres_base import ASCENDING
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.db.tables.integrations import IntegrationRow
from app.db.unit_of_work import unit_of_work
from app.helpers.slug_helpers import generate_integration_slug
from app.models.integration_models import (
    ComposioConfigDoc,
    Integration,
    IntegrationUpdate,
    StoredIntegrationTool,
    UserIntegrationDocument,
)
from app.models.mcp_config import MCPConfig
from app.models.oauth_models import IntegrationContent
from app.services.integrations.integration_resolver import IntegrationResolver
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = IntegrationsRepository()


def _integration(integration_id: str, name: str, **overrides: object) -> Integration:
    data: dict[str, object] = {
        "integration_id": integration_id,
        "name": name,
        "description": "desc",
        "category": "custom",
        "managed_by": "mcp",
        "source": "custom",
        "mcp_config": MCPConfig(server_url="https://mcp.example.com", requires_auth=False),
    }
    data.update(overrides)
    return Integration.model_validate(data)


def _iid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


async def _clone(make_user: MakeUser, integration_id: str, times: int = 1) -> None:
    """Have the given number of distinct users add the integration, as the marketplace add does."""
    for _ in range(times):
        user = await make_user(new_object_id())
        await user_integration_repository.create(
            UserIntegrationDocument(
                user_id=user, integration_id=integration_id, created_at=datetime.now(UTC)
            )
        )


@asynccontextmanager
async def _holding_advisory_lock(
    engine: AsyncEngine, lock_class: int, key: str
) -> AsyncGenerator[None]:
    """Hold the transaction-scoped advisory lock the repository takes for this key until the block ends."""
    async with engine.connect() as connection, connection.begin():
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(:lock_class, hashtext(:key))"),
            {"lock_class": lock_class, "key": key},
        )
        yield


async def _scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar()


class TestDocumentRoundTrip:
    async def test_a_created_integration_reads_back_whole(self) -> None:
        iid = _iid("full")
        mcp = MCPConfig(
            server_url="https://mcp.example.com/mcp",
            server_url_normalized="https://mcp.example.com/mcp",
            requires_auth=True,
            auth_type="oauth",
            oauth_scopes=["read", "write"],
            oauth_metadata={"token_endpoint": "https://mcp.example.com/token"},
        )
        content = IntegrationContent(use_cases=["triage the inbox"])

        created = await repo.create(
            _integration(
                iid,
                "Notion",
                mcp_config=mcp,
                content=content,
                tools=[StoredIntegrationTool(name="search", description="find pages")],
            )
        )
        got = await repo.get(iid)

        assert got is not None
        assert got == created
        assert got.mcp_config == mcp
        assert got.composio_config is None
        assert got.content == content
        assert got.tools == [StoredIntegrationTool(name="search", description="find pages")]
        assert got.updated_at is not None

    async def test_a_composio_config_round_trips_and_an_absent_mcp_config_stays_absent(
        self,
    ) -> None:
        iid = _iid("cmp")
        await repo.create(
            _integration(
                iid,
                "Linear",
                managed_by="composio",
                mcp_config=None,
                composio_config=ComposioConfigDoc(auth_config_id="ac_1", toolkit="linear"),
            )
        )

        got = await repo.get(iid)

        assert got is not None
        assert got.mcp_config is None
        assert got.composio_config == ComposioConfigDoc(auth_config_id="ac_1", toolkit="linear")

    async def test_get_missing_returns_none(self) -> None:
        assert await repo.get(_iid("absent")) is None

    async def test_an_update_rewrites_the_mcp_config_columns(self) -> None:
        iid = _iid("upd")
        await repo.create(_integration(iid, "Before"))

        updated = await repo.update(
            iid,
            IntegrationUpdate(
                name="After", mcp_config=MCPConfig(server_url="https://new.example.com")
            ),
        )

        assert updated is not None
        assert updated.name == "After"
        assert updated.mcp_config == MCPConfig(server_url="https://new.example.com")

    async def test_an_update_naming_other_fields_leaves_the_mcp_config(self) -> None:
        iid = _iid("keep")
        mcp = MCPConfig(
            server_url="https://mcp.example.com/mcp",
            requires_auth=True,
            auth_type="oauth",
            oauth_scopes=["read"],
            oauth_metadata={"token_endpoint": "https://mcp.example.com/token"},
        )
        await repo.create(_integration(iid, "Before", mcp_config=mcp))

        updated = await repo.update(iid, IntegrationUpdate(name="After"))

        assert updated is not None and updated.name == "After"
        assert updated.mcp_config == mcp


class TestFinders:
    async def test_find_by_id_prefix_or_name(self) -> None:
        iid = _iid("pref")
        name = f"Exact {uuid.uuid4().hex}"
        await repo.create(_integration(iid, name))

        by_prefix = await repo.find_by_id_prefix_or_name(iid[:8].upper())
        by_name = await repo.find_by_id_prefix_or_name(name.lower())

        assert by_prefix is not None and by_prefix.integration_id == iid
        assert by_name is not None and by_name.integration_id == iid
        assert await repo.find_by_id_prefix_or_name(_iid("missing")) is None

    async def test_a_prefix_is_matched_literally(self) -> None:
        await repo.create(_integration("plain-id", "Plain"))

        assert await repo.find_by_id_prefix_or_name("p%") is None
        assert await repo.find_by_id_prefix_or_name("p_ain") is None

    @pytest.mark.usefixtures("scans_in_heap_order")
    async def test_the_oldest_of_several_matches_is_resolved(self) -> None:
        token = uuid.uuid4().hex
        for month in (4, 2, 1, 3, 5, 6):
            await repo.create(
                _integration(
                    f"{token}-{month}", "Match", created_at=datetime(2026, month, 1, tzinfo=UTC)
                )
            )

        found = await repo.find_by_id_prefix_or_name(token)

        assert found is not None and found.integration_id == f"{token}-1"

    async def test_the_cached_find_is_served_from_redis(self, pg_engine: AsyncEngine) -> None:
        iid = _iid("cached")
        await repo.create(_integration(iid, "Before"))
        found = await repo.find_by_id_prefix_or_name(iid)
        assert found is not None and found.name == "Before"
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE integrations SET name = 'Behind' WHERE integration_id = :i"),
                {"i": iid},
            )

        cached = await repo.find_by_id_prefix_or_name(iid)

        assert cached is not None and cached.name == "Before"

    async def test_a_repository_write_invalidates_the_cached_find(
        self, make_user: MakeUser
    ) -> None:
        owner = await make_user(new_object_id())
        iid = _iid("inval")
        await repo.create(_integration(iid, "Doomed", created_by=owner))
        assert await repo.find_by_id_prefix_or_name(iid) is not None

        assert await repo.delete_custom(iid, owner)

        assert await repo.find_by_id_prefix_or_name(iid) is None

    async def test_get_custom_and_for_user_guards(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        iid, platform = _iid("cc"), _iid("pl")
        await repo.create(_integration(iid, "Owned", created_by=owner))
        await repo.create(_integration(platform, "Platform", source="platform", created_by=owner))

        custom = await repo.get_custom(iid)
        owned = await repo.get_custom_for_user(iid, owner)

        assert custom is not None and custom.integration_id == iid
        assert await repo.get_custom(platform) is None
        assert owned is not None and owned.integration_id == iid
        assert await repo.get_custom_for_user(iid, new_object_id()) is None

    async def test_get_public_and_by_creator(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        pub, priv = _iid("gp"), _iid("gpp")
        await repo.create(_integration(pub, "Pub", is_public=True, created_by=owner))
        await repo.create(_integration(priv, "Priv", created_by=owner))

        assert (await repo.get_public(pub)) is not None
        assert await repo.get_public(priv) is None
        assert (await repo.get_by_creator(pub, owner)) is not None
        assert await repo.get_by_creator(pub, new_object_id()) is None

    async def test_find_by_ids_reads_custom_integrations_only(
        self, make_integration: MakeIntegration
    ) -> None:
        a, b = _iid("a"), _iid("b")
        platform = await make_integration(_iid("platform"))
        await repo.create(_integration(a, "A"))
        await repo.create(_integration(b, "B", is_public=True))
        await repo.create(_integration(_iid("unasked"), "Unasked", is_public=True))

        found = await repo.find_by_ids([a, b, platform, "gmail", _iid("missing")])
        public = await repo.community_by_ids([a, b, platform])

        assert {i.integration_id for i in found} == {a, b}
        assert [i.integration_id for i in public] == [b]

    async def test_get_by_creator_needs_the_id_as_well_as_the_creator(
        self, make_user: MakeUser
    ) -> None:
        owner = await make_user(new_object_id())
        await repo.create(_integration(_iid("mine"), "Mine", created_by=owner))

        assert await repo.get_by_creator(_iid("absent"), owner) is None

    async def test_platform_rows_are_not_listed_deleted_or_found_as_custom(
        self, make_user: MakeUser
    ) -> None:
        owner = await make_user(new_object_id())
        platform, custom = _iid("pl"), _iid("cu")
        keyed = MCPConfig(server_url="https://host/mcp", server_url_normalized="https://host/mcp")
        await repo.create(
            _integration(
                platform,
                "Listed",
                source="platform",
                is_public=True,
                created_by=owner,
                mcp_config=keyed,
            )
        )
        await repo.create(_integration(custom, "Custom", created_by=owner))
        unpublished = _iid("up")
        await repo.create(
            _integration(unpublished, "Unpublished", source="platform", created_by=owner)
        )

        assert await repo.get_custom_for_user(platform, owner) is None
        assert await repo.get_custom_for_user(_iid("absent"), owner) is None
        assert await repo.find_custom_by_server_url("https://host/mcp", owner) is None
        assert (
            await repo.publish(
                unpublished, created_by=owner, category="dev", name="Unpublished", content=None
            )
            is None
        )
        assert await repo.delete_custom(platform, owner) is False
        assert await repo.get(platform) is not None
        assert platform not in {i.integration_id for i in await repo.list_public_custom()}
        assert platform in await repo.platform_ids()
        assert custom not in await repo.platform_ids()

    @pytest.mark.usefixtures("scans_in_heap_order")
    async def test_published_at_server_finds_only_another_published_one(self) -> None:
        host = f"mcp-{uuid.uuid4().hex}.test"
        mine, theirs, private = _iid("mine"), _iid("theirs"), _iid("private")
        url = f"https://{host}/mcp"
        config = MCPConfig(server_url=url, server_url_normalized=url, requires_auth=False)
        await repo.create(_integration(mine, "Mine", is_public=True, mcp_config=config))
        await repo.create(_integration(private, "Private", mcp_config=config))

        ours = _integration(
            _iid("ours"), "Ours", source="platform", is_public=True, mcp_config=config
        )
        await repo.create(ours)

        assert await repo.published_at_server(f"https://{host}/mcp", except_id=mine) is None
        await repo.create(_integration(theirs, "Theirs", is_public=True, mcp_config=config))

        found = await repo.published_at_server(f"https://{host.upper()}/mcp/", except_id=mine)
        assert found is not None and found.integration_id == theirs
        assert await repo.published_at_server("not a url", except_id=mine) is None

    async def test_list_public_custom_newest_first_and_by_category(self) -> None:
        for month in (4, 2, 6, 3, 5, 1):
            await repo.create(
                _integration(
                    _iid(f"m{month}"),
                    f"M{month}",
                    is_public=True,
                    category="dev",
                    created_at=datetime(2026, month, 1, tzinfo=UTC),
                )
            )
        await repo.create(_integration(_iid("priv"), "Priv", category="dev"))
        await repo.create(_integration(_iid("other"), "Other", is_public=True, category="comms"))

        in_dev = [i.name for i in await repo.list_public_custom("dev")]
        everywhere = [i.name for i in await repo.list_public_custom("all")]

        assert in_dev == ["M6", "M5", "M4", "M3", "M2", "M1"]
        assert sorted(everywhere) == sorted([*in_dev, "Other"])


class TestWrites:
    async def test_clone_count_counts_holders_other_than_the_creator(
        self, make_user: MakeUser
    ) -> None:
        owner = await make_user(new_object_id())
        iid = _iid("cl")
        await repo.create(_integration(iid, "Cloney", created_by=owner, is_public=True))
        await user_integration_repository.create(
            UserIntegrationDocument(user_id=owner, integration_id=iid, created_at=datetime.now(UTC))
        )
        await _clone(make_user, iid, times=2)

        got = await repo.community_by_ids([iid])

        assert [i.clone_count for i in got] == [2]

    async def test_clone_count_follows_a_holder_removing_the_integration(
        self, make_user: MakeUser
    ) -> None:
        iid = _iid("cl")
        await repo.create(_integration(iid, "Cloney", is_public=True))
        await _clone(make_user, iid, times=3)
        holder = (await user_integration_repository.user_ids_with_integration(iid))[0]

        await user_integration_repository.delete_for_user(holder, iid)

        assert [i.clone_count for i in await repo.community_by_ids([iid])] == [2]

    async def test_set_mcp_auth_needs_an_mcp_config(self) -> None:
        iid, composio = _iid("auth"), _iid("cmp")
        await repo.create(_integration(iid, "Auther"))
        await repo.create(
            _integration(
                composio,
                "Composio",
                managed_by="composio",
                mcp_config=None,
                composio_config=ComposioConfigDoc(auth_config_id="ac", toolkit="x"),
            )
        )

        assert await repo.set_mcp_auth(iid, True, "oauth") is True
        assert await repo.set_mcp_auth(composio, True, "oauth") is False
        assert await repo.set_mcp_auth(_iid("absent"), True, "oauth") is False
        got = await repo.get(iid)
        assert got is not None and got.mcp_config is not None
        assert (got.mcp_config.requires_auth, got.mcp_config.auth_type) == (True, "oauth")
        assert (got.requires_auth, got.auth_type) == (True, "oauth")

    async def test_publish_appends_a_suffix_when_the_slug_is_taken(
        self, make_user: MakeUser
    ) -> None:
        owner = await make_user(new_object_id())
        first, second = _iid("sa"), _iid("sb")
        for iid in (first, second):
            await repo.create(_integration(iid, "My Tool", created_by=owner))
        token = uuid.uuid4().hex

        first_slug = await repo.publish(
            first, created_by=owner, category=token, name="My Tool", content=None
        )
        second_slug = await repo.publish(
            second, created_by=owner, category=token, name="My Tool", content=None
        )

        assert first_slug is not None
        assert second_slug == f"{first_slug}-2"

    async def test_a_publish_waits_only_for_a_lock_held_on_its_own_slug(
        self, make_user: MakeUser, pg_engine: AsyncEngine
    ) -> None:
        owner = await make_user(new_object_id())
        held, free = _iid("lh"), _iid("lf")
        await repo.create(_integration(held, "Held Name", created_by=owner))
        await repo.create(_integration(free, "Free Name", created_by=owner))
        publish_held = repo.publish(
            held, created_by=owner, category="dev", name="Held Name", content=None
        )

        async with _holding_advisory_lock(
            pg_engine, INTEGRATION_SLUG_LOCK_CLASS, generate_integration_slug("Held Name", "dev")
        ):
            waiting = asyncio.create_task(publish_held)
            free_slug = await repo.publish(
                free, created_by=owner, category="dev", name="Free Name", content=None
            )
            await await_lock_wait(pg_engine)
            still_waiting = not waiting.done()
        held_slug = await asyncio.wait_for(waiting, timeout=5)

        assert still_waiting
        assert (free_slug, held_slug) == ("free-name-mcp-dev", "held-name-mcp-dev")

    async def test_publish_falls_back_to_an_id_suffix_once_every_numbered_slug_is_taken(
        self, make_user: MakeUser
    ) -> None:
        owner = await make_user(new_object_id())
        category = uuid.uuid4().hex[:12]
        base = generate_integration_slug("Crowded", category)
        for slug in (base, *(f"{base}-{n}" for n in range(2, 100))):
            await repo.create(
                _integration(_iid("held"), "Held", is_public=True, category=category, slug=slug)
            )
        last, beyond = _iid("last"), _iid("beyond")
        for iid in (last, beyond):
            await repo.create(_integration(iid, "Crowded", created_by=owner))

        slugs = [
            await repo.publish(
                iid, created_by=owner, category=category, name="Crowded", content=None
            )
            for iid in (last, beyond)
        ]

        assert slugs == [f"{base}-100", f"{base}-{beyond[:6]}"]

    async def test_publish_and_unpublish(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        iid, other = _iid("pb"), _iid("pb2")
        await repo.create(_integration(iid, "Publishable", created_by=owner))
        await repo.create(_integration(other, "Other", created_by=owner))
        content = IntegrationContent(use_cases=["a"])

        published = await repo.publish(
            iid,
            created_by=owner,
            category="dev",
            name="Publishable",
            content=content,
        )
        republished = await repo.publish(
            iid, created_by=owner, category="dev", name="Publishable", content=None
        )
        intruded = await repo.publish(
            other,
            created_by=new_object_id(),
            category="dev",
            name="Other",
            content=None,
        )

        assert (published, republished, intruded) == ("publishable-mcp-dev", None, None)
        got = await repo.get(iid)
        assert got is not None
        assert (got.is_public, got.slug, got.category, got.content) == (
            True,
            "publishable-mcp-dev",
            "dev",
            content,
        )
        assert got.published_at is not None
        assert await repo.unpublish(iid) is True
        after = await repo.get(iid)
        assert after is not None and (after.is_public, after.published_at) == (False, None)

    async def test_a_republish_without_content_clears_the_old_copy(
        self, make_user: MakeUser, pg_engine: AsyncEngine
    ) -> None:
        owner = await make_user(new_object_id())
        iid = _iid("rp")
        await repo.create(_integration(iid, "Republished", created_by=owner))
        await repo.publish(
            iid,
            created_by=owner,
            category="dev",
            name="Republished",
            content=IntegrationContent(use_cases=["old"]),
        )
        await repo.unpublish(iid)

        await repo.publish(iid, created_by=owner, category="dev", name="Republished", content=None)

        assert (
            await _scalar(
                pg_engine,
                "SELECT content IS NULL FROM integrations WHERE integration_id = :i",
                i=iid,
            )
            is True
        )

    async def test_delete_custom_is_owner_scoped(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        iid = _iid("cd")
        await repo.create(_integration(iid, "ToDelete", created_by=owner))

        assert await repo.delete_custom(iid, new_object_id()) is False
        assert await repo.get(iid) is not None
        assert await repo.delete_custom(iid, owner) is True
        assert await repo.get(iid) is None

    async def test_erasing_a_creator_takes_only_what_nobody_else_uses(
        self, make_user: MakeUser
    ) -> None:
        owner, other = await make_user(new_object_id()), await make_user(new_object_id())
        private, public, shared, theirs = (_iid(p) for p in ("pr", "pu", "sh", "th"))
        await repo.create(_integration(private, "Mine", created_by=owner))
        await repo.create(_integration(public, "Published", created_by=owner, is_public=True))
        await repo.create(_integration(shared, "Shared", created_by=owner))
        await repo.create(_integration(theirs, "Theirs", created_by=other))
        platform = _iid("pl")
        await repo.create(_integration(platform, "Built in", created_by=owner, source="platform"))
        for holder, held in ((owner, private), (owner, shared), (other, shared)):
            await user_integration_repository.create(
                UserIntegrationDocument(user_id=holder, integration_id=held)
            )

        assert await repo.delete_private_of(owner) == 1

        kept = {iid for iid in (private, public, shared, theirs) if await repo.get(iid)}
        assert kept == {public, shared, theirs}
        assert await repo.get(platform) is not None


class TestCreatorJoin:
    async def test_a_published_integration_carries_its_creators_name_and_picture(
        self, make_user: MakeUser, pg_engine: AsyncEngine
    ) -> None:
        creator = await make_user(new_object_id())
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE users SET name = 'Ada', picture = 'https://p/ada.png' WHERE id = :u"),
                {"u": creator},
            )
        slug = f"hydrated-{uuid.uuid4().hex}"
        await repo.create(
            _integration(_iid("h"), "Hydrated", is_public=True, slug=slug, created_by=creator)
        )
        await repo.create(_integration(_iid("p"), "Private twin", slug=slug, created_by=creator))

        got = await repo.get_public_by_slug(slug)

        assert got is not None and got.name == "Hydrated"
        assert got.creator is not None
        assert (got.creator.name, got.creator.picture) == ("Ada", "https://p/ada.png")

    async def test_deleting_the_creator_keeps_the_integration_with_no_creator(
        self, make_user: MakeUser, pg_engine: AsyncEngine
    ) -> None:
        creator = await make_user(new_object_id())
        iid, slug = _iid("kept"), f"kept-{uuid.uuid4().hex}"
        await repo.create(_integration(iid, "Kept", is_public=True, slug=slug, created_by=creator))

        assert await user_repository.delete(creator) is True

        got = await repo.get_public_by_slug(slug)
        assert got is not None
        assert (got.created_by, got.creator) == (None, None)
        assert (
            await _scalar(
                pg_engine, "SELECT created_by FROM integrations WHERE integration_id = :i", i=iid
            )
            is None
        )

    async def test_each_listing_carries_its_own_creator_once(
        self, make_user: MakeUser, pg_engine: AsyncEngine
    ) -> None:
        first, second = await make_user(new_object_id()), await make_user(new_object_id())
        async with pg_engine.begin() as connection:
            for user, name in ((first, "First"), (second, "Second")):
                await connection.execute(
                    text("UPDATE users SET name = :n WHERE id = :u"), {"n": name, "u": user}
                )
        iid, slug = _iid("owned"), f"owned-{uuid.uuid4().hex}"
        await repo.create(_integration(iid, "Owned", is_public=True, slug=slug, created_by=second))

        by_slug = await repo.get_public_by_slug(slug)
        listed = await repo.community_by_ids([iid])

        assert by_slug is not None and by_slug.creator is not None
        assert by_slug.creator.name == "Second"
        assert [i.creator.name for i in listed if i.creator] == ["Second"]
        assert await repo.get_public_by_slug(f"unheld-{uuid.uuid4().hex}") is None

    @pytest.mark.usefixtures("scans_in_heap_order")
    async def test_a_public_id_prefix_is_matched_literally_and_resolves_the_oldest(self) -> None:
        token = uuid.uuid4().hex
        for month in (4, 2, 1, 3, 5, 6):
            await repo.create(
                _integration(
                    f"{token}-{month}",
                    "Match",
                    is_public=True,
                    created_at=datetime(2026, month, 1, tzinfo=UTC),
                )
            )
        await repo.create(_integration(_iid("private"), "Private"))

        found = await repo.get_public_by_id_prefix(token)

        assert found is not None and found.integration_id == f"{token}-1"
        assert await repo.get_public_by_id_prefix(f"{token[:4]}%") is None
        assert await repo.get_public_by_id_prefix(f"{token[:2]}_{token[3:6]}") is None

    async def test_get_public_by_id_prefix_and_community_by_ids(self) -> None:
        a, b = f"AbCdEf-{uuid.uuid4().hex}", _iid("b")
        await repo.create(_integration(a, "A", is_public=True))
        await repo.create(_integration(b, "B", is_public=True))

        by_prefix = await repo.get_public_by_id_prefix(a[:6].lower())
        hits = await repo.community_by_ids([b, a])

        assert by_prefix is not None and by_prefix.integration_id == a
        assert {i.integration_id for i in hits} == {a, b}
        assert all(i.creator is None for i in hits)

    async def test_community_search_matches_names_and_tools(self, make_user: MakeUser) -> None:
        token = uuid.uuid4().hex
        for n in range(3):
            iid = _iid(f"cs{n}")
            await repo.create(
                _integration(
                    iid,
                    f"Searchable {token}",
                    is_public=True,
                    published_at=datetime(2026, 1, n + 1, tzinfo=UTC),
                )
            )
            await _clone(make_user, iid, times=n)
        by_tool = _iid("tool")
        await repo.create(
            _integration(
                by_tool,
                "Unrelated",
                is_public=True,
                tools=[StoredIntegrationTool(name="x", description=f"does {token.upper()}")],
            )
        )
        await repo.create(_integration(_iid("priv"), f"Private {token}"))

        total = await repo.count_community_search(token, "all")
        page = await repo.community_search(token, "all", offset=0, limit=2)

        assert total == 4
        assert [i.clone_count for i in page] == [2, 1]
        assert await repo.count_community_search("100%", "all") == 0

    async def test_community_browse_sorts_and_counts_published_rows(
        self, make_user: MakeUser
    ) -> None:
        cat = f"cat-{uuid.uuid4().hex}"
        for name, month, clones in (("Alpha", 1, 1), ("Bravo", 2, 9)):
            iid = _iid(name)
            await repo.create(
                _integration(
                    iid,
                    name,
                    is_public=True,
                    category=cat,
                    published_at=datetime(2026, month, 1, tzinfo=UTC),
                )
            )
            await _clone(make_user, iid, times=clones)
        await repo.create(_integration(_iid("c"), "Charlie", is_public=True, category=cat))

        assert await repo.count_community_browse(cat) == 2
        by_name = await repo.community_browse("name", cat, offset=0, limit=10)
        by_recent = await repo.community_browse("recent", cat, offset=0, limit=10)
        by_popular = await repo.community_browse("popular", cat, offset=1, limit=10)
        assert [i.name for i in by_name] == ["Alpha", "Bravo"]
        assert [i.name for i in by_recent] == ["Bravo", "Alpha"]
        assert [i.name for i in by_popular] == ["Alpha"]


class TestCommunityListings:
    async def test_a_search_reaches_every_field_and_only_the_integrations_own_tools(self) -> None:
        token = uuid.uuid4().hex
        wanted: dict[str, dict[str, object]] = {
            _iid("name"): {"name": f"Name {token}"},
            _iid("desc"): {"description": f"about {token}"},
            _iid("tname"): {"tools": [StoredIntegrationTool(name=f"tool_{token}")]},
            _iid("tdesc"): {
                "tools": [StoredIntegrationTool(name="t", description=f"does {token}")]
            },
        }
        for iid, fields in wanted.items():
            overrides: dict[str, object] = {"is_public": True, **fields}
            name = str(overrides.pop("name", "Plain"))
            await repo.create(_integration(iid, name, **overrides))
        await repo.create(
            _integration(
                _iid("decoy"),
                "Decoy",
                is_public=True,
                tools=[StoredIntegrationTool(name="plain", description="nothing")],
            )
        )

        found = await repo.community_search(token, "all", offset=0, limit=10)

        assert await repo.count_community_search(token, "all") == 4
        assert {i.integration_id for i in found} == set(wanted)

    async def test_a_search_matches_wildcard_characters_literally_in_every_field(self) -> None:
        token = f"x{uuid.uuid4().hex[:8]}"
        lookalike = f"{token}-zz"
        literal_hit = _iid("literal")
        await repo.create(_integration(literal_hit, f"has {token}%z", is_public=True))
        lookalikes: tuple[dict[str, object], ...] = (
            {"name": lookalike},
            {"description": lookalike},
            {"tools": [StoredIntegrationTool(name=lookalike)]},
            {"tools": [StoredIntegrationTool(name="t", description=lookalike)]},
        )
        for fields in lookalikes:
            overrides = {"is_public": True, **fields}
            name = str(overrides.pop("name", "Lookalike"))
            await repo.create(_integration(_iid("look"), name, **overrides))

        found = await repo.community_search(f"{token}%z", "all", offset=0, limit=10)

        assert await repo.count_community_search(f"{token}%z", "all") == 1
        assert [i.integration_id for i in found] == [literal_hit]

    async def test_search_and_browse_are_narrowed_to_one_category(self) -> None:
        token = uuid.uuid4().hex
        for category in ("dev", "dev", "comms"):
            await repo.create(
                _integration(
                    _iid(category),
                    f"Tool {token}",
                    is_public=True,
                    category=category,
                    published_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
            )

        for category, expected in (("dev", 2), ("comms", 1), ("all", 3)):
            searched = await repo.community_search(token, category, offset=0, limit=10)
            assert len(searched) == expected
            assert await repo.count_community_search(token, category) == expected
        browsed = await repo.community_browse("name", "dev", offset=0, limit=10)
        assert {i.category for i in browsed} == {"dev"}
        assert await repo.count_community_browse("dev") == 2
        assert await repo.count_community_browse("comms") == 1

    async def test_search_and_browse_pages_honour_offset_and_limit(
        self, make_user: MakeUser
    ) -> None:
        token = uuid.uuid4().hex
        for name, clones in (("Low", 0), ("Mid", 1), ("Top", 2)):
            iid = _iid(name)
            await repo.create(
                _integration(
                    iid,
                    f"{name} {token}",
                    is_public=True,
                    category=token,
                    published_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
            )
            await _clone(make_user, iid, times=clones)

        searched = await repo.community_search(token, token, offset=1, limit=1)
        browsed = await repo.community_browse("popular", token, offset=0, limit=2)
        unknown_sort = await repo.community_browse("no-such-sort", token, offset=0, limit=10)

        assert [i.clone_count for i in searched] == [1]
        assert [i.clone_count for i in browsed] == [2, 1]
        assert [i.clone_count for i in unknown_sort] == [2, 1, 0]

    async def test_listings_order_by_clone_count_in_either_direction(
        self, make_user: MakeUser
    ) -> None:
        token = uuid.uuid4().hex
        for name, clones in (("Two", 2), ("Zero", 0), ("One", 1)):
            iid = _iid(name)
            await repo.create(_integration(iid, name, is_public=True, category=token))
            await _clone(make_user, iid, times=clones)

        ascending = await repo._find_with_creators(
            IntegrationRow.category == token, sort=[("clone_count", ASCENDING)]
        )

        assert [i.clone_count for i in ascending] == [0, 1, 2]


class TestStoredTools:
    async def test_store_tools_replaces_and_keeps_order(
        self, make_integration: MakeIntegration
    ) -> None:
        iid = await make_integration(_iid("tools"))
        many = [StoredIntegrationTool(name=f"tool_{n:03d}") for n in range(790)]

        await repo.store_tools(iid, [StoredIntegrationTool(name="old")])
        await repo.store_tools(iid, many)

        assert await repo.get_tools(iid) == many
        assert await repo.get_tools(_iid("absent")) == []

    async def test_storing_the_list_already_stored_writes_nothing(
        self, make_integration: MakeIntegration, pg_engine: AsyncEngine
    ) -> None:
        """Production rewrote 450,000 rows in five days to keep a 4,700-row table the same."""
        iid = await make_integration(_iid("same"))
        tools = [StoredIntegrationTool(name=f"t{n}", description=f"does {n}") for n in range(3)]
        written_by = (
            "SELECT string_agg(xmin::text, ',' ORDER BY position) FROM integration_tools"
            " WHERE integration_id = :i"
        )
        assert await repo.store_tools(iid, tools) is True
        before = await _scalar(pg_engine, written_by, i=iid)

        assert await repo.store_tools(iid, list(tools)) is False
        assert await repo.store_tools_batch([(iid, tools)]) is False

        assert await _scalar(pg_engine, written_by, i=iid) == before

    async def test_a_reordered_or_reworded_list_is_a_change(
        self, make_integration: MakeIntegration
    ) -> None:
        iid, other = await make_integration(_iid("moved")), await make_integration(_iid("other"))
        a, b = StoredIntegrationTool(name="a"), StoredIntegrationTool(name="b")
        await repo.store_tools_batch([(iid, [a, b]), (other, [a])])

        assert await repo.store_tools(iid, [b, a]) is True
        reworded = [b, a.model_copy(update={"description": "new words"})]
        ids = sorted([iid, other])
        lists = {iid: reworded, other: [a]}
        assert await repo.store_tools_batch([(each, lists[each]) for each in ids]) is True

        assert await repo.get_tools(iid) == reworded

    async def test_tools_read_back_in_stored_position_wherever_they_are_read(
        self, make_integration: MakeIntegration, pg_engine: AsyncEngine
    ) -> None:
        custom, platform = _iid("ordered"), await make_integration(_iid("ordered-pl"))
        names = ["a", "b", "c"]
        await repo.create(
            _integration(custom, "Ordered", tools=[StoredIntegrationTool(name=n) for n in names])
        )
        await repo.store_tools(platform, [StoredIntegrationTool(name=n) for n in names])
        async with pg_engine.begin() as connection:
            await connection.execute(text("UPDATE integration_tools SET position = position + 10"))
            await connection.execute(text("UPDATE integration_tools SET position = 12 - position"))

        [document] = await repo.find_by_ids([custom])
        [record] = await repo.tools_by_ids([platform])

        assert [t.name for t in document.tools] == ["c", "b", "a"]
        assert [t.name for t in record.tools] == ["c", "b", "a"]
        assert [t.name for t in await repo.get_tools(platform)] == ["c", "b", "a"]

    async def test_a_tools_store_waits_only_for_a_lock_held_on_its_own_integration(
        self, make_integration: MakeIntegration, pg_engine: AsyncEngine
    ) -> None:
        held, free = await make_integration(_iid("held")), await make_integration(_iid("free"))
        tool = [StoredIntegrationTool(name="t")]

        async with _holding_advisory_lock(pg_engine, INTEGRATION_TOOLS_LOCK_CLASS, held):
            waiting = asyncio.create_task(repo.store_tools(held, tool))
            await repo.store_tools(free, tool)
            await await_lock_wait(pg_engine)
            still_waiting = not waiting.done()
        await asyncio.wait_for(waiting, timeout=5)

        assert still_waiting
        assert await repo.get_tools(held) == tool

    async def test_a_batch_naming_one_id_twice_stores_the_later_tools(
        self, make_integration: MakeIntegration
    ) -> None:
        iid = await make_integration(_iid("twice"))
        first, second = (
            [StoredIntegrationTool(name="first")],
            [StoredIntegrationTool(name="second")],
        )

        await repo.store_tools_batch([(iid, first), (iid, second)])

        assert await repo.get_tools(iid) == second

    async def test_a_store_racing_an_uncommitted_store_of_the_same_id_replaces_it(
        self, make_integration: MakeIntegration, pg_engine: AsyncEngine
    ) -> None:
        """Regression: the API and the worker store one provider's tools at boot; the loser hit a duplicate key."""
        iid = await make_integration(_iid("boot"))
        first_tools = [StoredIntegrationTool(name=f"first_{n}") for n in range(3)]
        second_tools = [StoredIntegrationTool(name="second")]
        holding = asyncio.Event()

        @unit_of_work
        async def first_process() -> None:
            await repo.store_tools(iid, first_tools)
            holding.set()
            await await_lock_wait(pg_engine)

        first = asyncio.create_task(first_process())
        await holding.wait()
        await repo.store_tools(iid, second_tools)
        await first

        assert await repo.get_tools(iid) == second_tools

    async def test_concurrent_batches_over_shared_ids_all_land_without_deadlock(
        self, make_integration: MakeIntegration
    ) -> None:
        ids = [await make_integration(_iid("batch")) for _ in range(4)]
        batches = [
            [(iid, [StoredIntegrationTool(name=f"w{writer}")]) for iid in order]
            for writer, order in enumerate([ids, list(reversed(ids)), ids[1:] + ids[:1]])
        ]

        await asyncio.gather(*(repo.store_tools_batch(batch) for batch in batches))

        for iid in ids:
            [stored] = await repo.get_tools(iid)
            assert stored.name in {"w0", "w1", "w2"}

    async def test_storing_tools_refreshes_the_cached_integration(self) -> None:
        iid = _iid("refresh")
        await repo.create(_integration(iid, "Refreshed"))
        assert (await repo.get(iid)) is not None

        await repo.store_tools(iid, [StoredIntegrationTool(name="fresh")])

        got = await repo.get(iid)
        assert got is not None and [t.name for t in got.tools] == ["fresh"]

    async def test_all_with_tools_and_tools_by_ids(self, make_integration: MakeIntegration) -> None:
        a, b, empty = _iid("ba"), await make_integration(_iid("bb")), _iid("empty")
        await repo.create(_integration(a, "Aname", icon_url="https://a.png"))
        await repo.create(_integration(empty, "Empty"))
        await repo.store_tools_batch(
            [(a, [StoredIntegrationTool(name="ta")]), (b, [StoredIntegrationTool(name="tb")])]
        )

        records = {r.integration_id: r for r in await repo.all_with_tools()}
        [asked] = await repo.tools_by_ids([a, empty])

        assert set(records) == {a, b}
        assert (records[a].name, records[a].icon_url) == ("Aname", "https://a.png")
        assert (records[b].name, [t.name for t in records[b].tools]) == (b, ["tb"])
        assert (asked.integration_id, [t.name for t in asked.tools]) == (a, ["ta"])

    async def test_tools_naming_no_integration_are_refused(self) -> None:
        with pytest.raises(RepositoryError):
            await repo.store_tools(_iid("unregistered"), [StoredIntegrationTool(name="s")])

    async def test_deleting_an_integration_deletes_its_tools(
        self, make_user: MakeUser, pg_engine: AsyncEngine
    ) -> None:
        owner = await make_user(new_object_id())
        iid = _iid("gone")
        await repo.create(
            _integration(iid, "Gone", created_by=owner, tools=[StoredIntegrationTool(name="t")])
        )

        assert await repo.delete_custom(iid, owner) is True

        assert (
            await _scalar(
                pg_engine, "SELECT count(*) FROM integration_tools WHERE integration_id = :i", i=iid
            )
            == 0
        )

    async def test_a_platform_row_does_not_resolve_as_a_custom_integration(
        self, make_integration: MakeIntegration
    ) -> None:
        stub, custom = await make_integration(_iid("stub")), _iid("custom")
        await repo.store_tools(stub, [StoredIntegrationTool(name="t1")])
        await repo.create(_integration(custom, "Mine"))

        resolved = await IntegrationResolver.resolve(custom)

        assert await IntegrationResolver.resolve(stub) is None
        assert resolved is not None and (resolved.source, resolved.name) == ("custom", "Mine")


class TestPlatformRegistry:
    async def test_every_code_catalogue_id_is_registered_as_a_platform_row(self) -> None:
        gmail = get_integration_by_id("gmail")
        assert gmail is not None

        assert "gmail" in await repo.platform_ids()
        assert await repo.get_custom("gmail") is None

    async def test_registering_again_refreshes_the_catalogue_copy(self) -> None:
        gmail = get_integration_by_id("gmail")
        assert gmail is not None

        await repo.register_platform([gmail.model_copy(update={"name": "Renamed"})])

        stored = await repo.get("gmail")
        assert stored is not None and (stored.name, stored.source) == ("Renamed", "platform")

    async def test_registering_never_touches_a_custom_row_of_that_id(self) -> None:
        iid = _iid("custom")
        await repo.create(_integration(iid, "Mine"))
        gmail = get_integration_by_id("gmail")
        assert gmail is not None

        await repo.register_platform([gmail.model_copy(update={"id": iid, "name": "Hijack"})])

        stored = await repo.get(iid)
        assert stored is not None and (stored.name, stored.source) == ("Mine", "custom")

    async def test_deleting_a_platform_row_cascades_to_what_names_it(
        self, make_integration: MakeIntegration, make_user: MakeUser, redis: Redis
    ) -> None:
        user = await make_user(new_object_id())
        iid = await make_integration(_iid("retired"))
        await repo.store_tools(iid, [StoredIntegrationTool(name="t")])
        await user_integration_repository.create(
            UserIntegrationDocument(user_id=user, integration_id=iid, created_at=datetime.now(UTC))
        )
        assert [
            r.integration_id for r in await user_integration_repository.list_for_user(user)
        ] == [iid]

        assert await repo.delete_platform(iid) is True

        assert await repo.get_tools(iid) == []
        assert await user_integration_repository.get_for_user(user, iid) is None
        assert await user_integration_repository.list_for_user(user) == []
        assert iid not in await repo.platform_ids()

    async def test_delete_platform_refuses_a_custom_integration(self) -> None:
        iid = _iid("custom")
        await repo.create(_integration(iid, "Mine"))

        assert await repo.delete_platform(iid) is False
        assert await repo.get(iid) is not None

    async def test_a_name_search_never_resolves_a_platform_row(self) -> None:
        assert await repo.find_by_id_prefix_or_name("gm") is None
        assert await repo.find_by_id_prefix_or_name("Gmail") is None


class TestCustomServerUrlDedup:
    async def test_find_matches_spelling_variants(self, make_user: MakeUser) -> None:
        owner = await make_user(new_object_id())
        iid = _iid("sp")
        await repo.create(
            _integration(
                iid,
                "Spelled",
                created_by=owner,
                mcp_config=MCPConfig(
                    server_url="https://host/mcp", server_url_normalized="https://host/mcp"
                ),
            )
        )

        for spelling in ("https://host/mcp/", "HTTPS://HOST/mcp", "https://host/mcp#frag"):
            found = await repo.find_custom_by_server_url(spelling, owner)
            assert found is not None and found.integration_id == iid
        assert await repo.find_custom_by_server_url("https://host/other", owner) is None
        assert await repo.find_custom_by_server_url("https://host/mcp", new_object_id()) is None

    async def test_the_unique_index_refuses_a_creators_second_row_at_one_url(
        self, make_user: MakeUser
    ) -> None:
        owner, other = await make_user(new_object_id()), await make_user(new_object_id())
        keyed = MCPConfig(server_url="https://host/mcp", server_url_normalized="https://host/mcp")
        await repo.create(_integration(_iid("d1"), "First", created_by=owner, mcp_config=keyed))
        await repo.create(_integration(_iid("k1"), "Keyless", created_by=owner))
        await repo.create(_integration(_iid("k2"), "Keyless", created_by=owner))

        with pytest.raises(AlreadyExistsError):
            await repo.create(
                _integration(_iid("d2"), "Second", created_by=owner, mcp_config=keyed)
            )
        await repo.create(_integration(_iid("d3"), "Third", created_by=other, mcp_config=keyed))
