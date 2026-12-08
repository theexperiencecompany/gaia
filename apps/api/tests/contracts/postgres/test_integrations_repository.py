"""IntegrationsRepository on real Postgres: the catalogue row, its stored tools, and the creator join."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import uuid

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.config.oauth_config import get_integration_by_id
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.integrations import IntegrationsRepository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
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

        found = await repo.find_by_ids([a, b, platform, "gmail", _iid("missing")])
        public = await repo.community_by_ids([a, b, platform])

        assert {i.integration_id for i in found} == {a, b}
        assert [i.integration_id for i in public] == [b]

    async def test_list_public_custom_newest_first_and_by_category(self) -> None:
        await repo.create(
            _integration(
                _iid("old"),
                "Old",
                is_public=True,
                category="dev",
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        await repo.create(
            _integration(
                _iid("new"),
                "New",
                is_public=True,
                category="dev",
                created_at=datetime(2026, 2, 1, tzinfo=UTC),
            )
        )
        await repo.create(_integration(_iid("priv"), "Priv"))
        await repo.create(_integration(_iid("other"), "Other", is_public=True, category="comms"))

        assert [i.name for i in await repo.list_public_custom("dev")] == ["New", "Old"]
        assert {i.name for i in await repo.list_public_custom("all")} == {"New", "Old", "Other"}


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

    async def test_a_store_racing_an_uncommitted_store_of_the_same_id_replaces_it(
        self, make_integration: MakeIntegration
    ) -> None:
        """Regression: the API and the worker store one provider's tools at boot; the loser hit a duplicate key."""
        iid = await make_integration(_iid("boot"))
        first_tools = [StoredIntegrationTool(name=f"first_{n}") for n in range(3)]
        second_tools = [StoredIntegrationTool(name="second")]
        holding = asyncio.Event()

        async def first_process() -> None:
            async with unit_of_work():
                await repo.store_tools(iid, first_tools)
                holding.set()
                await asyncio.sleep(0.3)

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
