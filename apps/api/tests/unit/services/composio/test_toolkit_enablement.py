"""Enabling a Composio toolkit creates its auth config and makes it connectable on the instance."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import composio_client
from composio_client.types.toolkit_list_response import Item as ToolkitListItem
from composio_client.types.toolkit_retrieve_response import ToolkitRetrieveResponse
import fakeredis.aioredis
import httpx
from pydantic import JsonValue
import pytest

from app.config.oauth_config import (
    get_integration_by_id,
    set_instance_integrations,
    set_user_toolkit_integrations,
)
from app.config.settings import settings
from app.constants.cache import MY_INTEGRATIONS_SNAPSHOT_KEY
from app.constants.integrations import MAX_USER_ADDED_TOOLKITS, IntegrationStatus
from app.db.redis import redis_cache
from app.models.composio_toolkit_models import ComposioToolkitDoc, ToolkitRecord
from app.models.oauth_models import OAuthIntegration
from app.models.runtime_models import InstanceSettingsDocument
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.services.composio import (
    auth_config_resolver,
    instance_toolkits,
    toolkit_catalog,
    toolkit_enablement,
    user_toolkits,
)
from app.services.composio.auth_config_resolver import resolve_auth_configs
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.composio.toolkit_catalog import (
    addable_without_credentials,
    catalog_page,
    search_toolkits,
    takes_users_key,
)
from app.services.composio.toolkit_enablement import (
    AddedToolkit,
    AuthPlan,
    add_toolkit_for_user,
    disable_toolkit,
    enable_toolkit,
    plan_auth,
    toolkit_detail,
)
from app.services.providers.provider_credentials_service import ProviderConfig
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationToolkitAdded,
    IntegrationToolkitEnabled,
)
from tests.composio_toolkit_fakes import FakeIntegrationRegistry, FakeToolkitsRepository
from tests.helpers import captured_wide_event

ADMIN = "a" * 24
U0 = "0" * 24
U1 = "1" * 24
U2 = "2" * 24


def _item(
    slug: str, name: str, *, managed: bool, schemes: list[str], no_auth: bool = False
) -> ToolkitListItem:
    return ToolkitListItem.model_validate(
        {
            "deprecated": {"toolkitId": slug},
            "is_local_toolkit": False,
            "name": name,
            "slug": slug,
            "auth_schemes": schemes,
            "composio_managed_auth_schemes": schemes if managed else [],
            "no_auth": no_auth,
            "meta": {
                "categories": [{"id": "crm", "name": "crm"}],
                "created_at": "",
                "description": f"{name} description",
                "logo": f"https://logos.composio.dev/api/{slug}",
                "tools_count": 10,
                "triggers_count": 0,
                "updated_at": "",
                "version": "1",
            },
        }
    )


def _field(name: str, *, secret: bool = False) -> dict[str, object]:
    return {
        "name": name,
        "displayName": name.replace("_", " ").title(),
        "description": name,
        "required": False,
        "type": "string",
        "is_secret": secret,
    }


def _retrieved(
    *, managed: list[str], mode: str, required: list[dict[str, object]] | None = None
) -> ToolkitRetrieveResponse:
    no_fields: dict[str, list[dict[str, object]]] = {"required": [], "optional": []}
    creation = {"required": required or [], "optional": [_field("scopes")] if required else []}
    return ToolkitRetrieveResponse.model_validate(
        {
            "deprecated": {"rawProxyInfoByAuthSchemes": [], "toolkitId": "x"},
            "enabled": True,
            "is_local_toolkit": False,
            "name": "x",
            "slug": "x",
            "meta": {
                "available_versions": [],
                "categories": [],
                "created_at": "",
                "description": "",
                "logo": "",
                "tools_count": 0,
                "triggers_count": 0,
                "updated_at": "",
                "version": "1",
            },
            "composio_managed_auth_schemes": managed,
            "auth_config_details": [
                {
                    "mode": mode,
                    "name": mode,
                    "fields": {
                        "auth_config_creation": creation,
                        "connected_account_initiation": no_fields,
                    },
                }
            ],
        }
    )


CATALOG = [
    _item("attio", "Attio", managed=True, schemes=["OAUTH2"]),
    _item("coda", "Coda", managed=False, schemes=["API_KEY"]),
    _item("affinity", "Affinity", managed=False, schemes=["OAUTH2"]),
    _item("hackernews", "Hacker News", managed=False, schemes=["NO_AUTH"], no_auth=True),
    _item("github", "GitHub", managed=True, schemes=["OAUTH2"]),
]

RETRIEVED = {
    "attio": _retrieved(managed=["OAUTH2"], mode="OAUTH2"),
    "coda": _retrieved(managed=[], mode="API_KEY"),
    "affinity": _retrieved(
        managed=[],
        mode="OAUTH2",
        required=[_field("client_id"), _field("client_secret", secret=True)],
    ),
    "hackernews": _retrieved(managed=[], mode="NO_AUTH"),
    "github": _retrieved(managed=["OAUTH2"], mode="OAUTH2"),
}


class FakeInstanceSettings:
    def __init__(self) -> None:
        self.values: dict[str, dict[str, JsonValue]] = {}

    async def find_by_key(self, key: str) -> InstanceSettingsDocument | None:
        if key not in self.values:
            return None
        return InstanceSettingsDocument(key=key, value=self.values[key])

    async def set_value(self, key: str, value: dict[str, JsonValue]) -> None:
        self.values[key] = value


class FakeComposio:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict[str, object]]] = []
        self.store = FakeInstanceSettings()
        self.registry = FakeIntegrationRegistry()
        self.index_toolkit_tools = AsyncMock()

    async def list_toolkits(self) -> list[ToolkitListItem]:
        return CATALOG

    async def get_toolkit(self, slug: str) -> ToolkitRetrieveResponse:
        return RETRIEVED[slug]

    async def create_auth_config(self, slug: str, options: dict[str, object]) -> str:
        self.created.append((slug, options))
        return f"ac_{slug}"


@pytest.fixture
async def composio(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> AsyncIterator[FakeComposio]:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "COMPOSIO_AUTH_CONFIG_OVERRIDES", {})
    fake = FakeComposio()
    monkeypatch.setattr(instance_toolkits, "instance_settings_repository", fake.store)
    monkeypatch.setattr(instance_toolkits, "integration_repository", fake.registry)
    monkeypatch.setattr(user_toolkits, "integration_repository", fake.registry)
    monkeypatch.setattr(auth_config_resolver, "instance_settings_repository", fake.store)
    monkeypatch.setattr(toolkit_catalog, "get_composio_service", lambda: fake)
    # The catalog here is Composio's own words; GAIA's are test_app_details.py's.
    monkeypatch.setattr(toolkit_catalog, "app_details", dict)
    monkeypatch.setattr(
        toolkit_catalog,
        "resolve_provider_config",
        AsyncMock(return_value=ProviderConfig(api_key="ck_test")),
    )
    monkeypatch.setattr(toolkit_enablement, "get_composio_service", lambda: fake)
    monkeypatch.setattr(toolkit_enablement, "_index_toolkit_tools", fake.index_toolkit_tools)
    auth_config_resolver.invalidate_auth_config_cache()
    yield fake
    set_instance_integrations([])
    auth_config_resolver.invalidate_auth_config_cache()


def test_a_managed_toolkit_plans_composios_own_app_with_no_fields() -> None:
    plan = plan_auth(RETRIEVED["attio"])

    assert (plan.scheme, plan.composio_managed, plan.fields) == ("OAUTH2", True, [])


def test_an_api_key_toolkit_plans_custom_auth_with_no_creation_fields() -> None:
    plan = plan_auth(RETRIEVED["coda"])

    assert (plan.scheme, plan.composio_managed, plan.fields) == ("API_KEY", False, [])


def test_an_unmanaged_oauth_toolkit_asks_for_exactly_its_creation_fields() -> None:
    plan = plan_auth(RETRIEVED["affinity"])

    assert plan.scheme == "OAUTH2"
    assert [(f.name, f.required, f.is_secret) for f in plan.fields] == [
        ("client_id", True, False),
        ("client_secret", True, True),
        ("scopes", False, False),
    ]


def test_a_sign_in_that_needs_nothing_from_gaia_wins_over_an_earlier_one_that_does() -> None:
    needs_an_app = _retrieved(managed=[], mode="DCR_OAUTH", required=[_field("client_id")])
    needs_nothing = _retrieved(managed=[], mode="API_KEY")
    both = needs_an_app.model_copy(
        update={
            "auth_config_details": [
                *(needs_an_app.auth_config_details or []),
                *(needs_nothing.auth_config_details or []),
            ]
        }
    )

    assert plan_auth(both) == AuthPlan(scheme="API_KEY", composio_managed=False, fields=[])


def test_a_no_auth_toolkit_has_no_plan() -> None:
    assert plan_auth(RETRIEVED["hackernews"]) == AuthPlan(
        scheme=None, composio_managed=False, fields=[]
    )


@pytest.mark.parametrize(
    ("managed", "scheme"),
    [(["API_KEY", "OAUTH2"], "OAUTH2"), (["API_KEY", "BASIC"], "API_KEY")],
)
def test_a_managed_toolkit_prefers_oauth_else_composios_first_scheme(
    managed: list[str], scheme: str
) -> None:
    assert plan_auth(_retrieved(managed=managed, mode="OAUTH2")).scheme == scheme


async def test_the_detail_names_the_scheme_and_the_fields_enabling_needs(
    composio: FakeComposio,
) -> None:
    detail = await toolkit_detail("affinity")

    assert detail.toolkit.slug == "affinity"
    assert (detail.auth_scheme, detail.composio_managed) == ("OAUTH2", False)
    assert [f.name for f in detail.fields] == ["client_id", "client_secret", "scopes"]


async def test_enabling_a_toolkit_not_in_code_makes_it_a_connectable_integration(
    composio: FakeComposio,
) -> None:
    async with captured_wide_event() as event:
        result = await enable_toolkit("attio", {}, admin_id=ADMIN)

    assert (result.integration_id, result.auth_config_id, result.origin) == (
        "attio",
        "ac_attio",
        "instance",
    )
    assert composio.created == [
        ("attio", {"type": "use_composio_managed_auth", "name": "GAIA Attio"})
    ]
    integration = get_integration_by_id("attio")
    assert integration is not None and integration.origin == "instance"
    assert (await resolve_auth_configs())["attio"].auth_config_id == "ac_attio"
    assert await instance_toolkits.stored_toolkits() == {
        "attio": ToolkitRecord(
            slug="attio",
            name="Attio",
            description="Attio description",
            logo="https://logos.composio.dev/api/attio",
            category="sales",
            auth_scheme="OAUTH2",
        )
    }
    composio.index_toolkit_tools.assert_called_once_with(integration)
    assert event["composio_toolkit"] == {
        "slug": "attio",
        "integration_id": "attio",
        "origin": "instance",
        "composio_managed": True,
        "auth_scheme": "OAUTH2",
    }


async def test_a_toolkit_composio_files_under_no_category_is_stored_uncategorised(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    coda = CATALOG[1]
    uncategorised = coda.model_copy(
        update={"meta": coda.meta.model_copy(update={"categories": []})}
    )
    monkeypatch.setattr(composio, "list_toolkits", AsyncMock(return_value=[uncategorised]))

    await enable_toolkit("coda", {}, admin_id=ADMIN)

    stored = await instance_toolkits.stored_toolkits()
    assert stored["coda"].category == "other"  # Composio's own name for its uncategorised toolkits


async def test_enabling_a_built_in_toolkit_sets_up_the_code_integration(
    composio: FakeComposio,
) -> None:
    result = await enable_toolkit("github", {}, admin_id=ADMIN)

    assert (result.integration_id, result.origin) == ("github", "code")
    assert (await resolve_auth_configs())["github"].auth_config_id == "ac_github"
    assert await instance_toolkits.stored_toolkits() == {}
    composio.index_toolkit_tools.assert_not_called()


async def test_an_unmanaged_oauth_toolkit_sends_the_supplied_credentials(
    composio: FakeComposio,
) -> None:
    await enable_toolkit(
        "affinity", {"client_id": "id-1", "client_secret": " s3 ", "other": "x"}, admin_id=ADMIN
    )

    assert composio.created == [
        (
            "affinity",
            {
                "type": "use_custom_auth",
                "auth_scheme": "OAUTH2",
                "name": "GAIA Affinity",
                "credentials": {"client_id": "id-1", "client_secret": "s3"},
            },
        )
    ]


async def test_a_missing_required_field_is_refused_before_composio_is_called(
    composio: FakeComposio,
) -> None:
    with pytest.raises(AppError) as raised:
        await enable_toolkit("affinity", {"client_id": " "}, admin_id=ADMIN)

    assert raised.value == AppError(
        message="Affinity needs Client Id, Client Secret to create its auth config",
        fix="Fill in every required field and enable it again",
        status_code=422,
        code="composio_auth_fields_missing",
        public={"missing_fields": ["Client Id", "Client Secret"]},
    )
    assert composio.created == []
    assert get_integration_by_id("affinity") is None


async def test_a_no_auth_toolkit_is_refused(composio: FakeComposio) -> None:
    with pytest.raises(AppError) as raised:
        await enable_toolkit("hackernews", {}, admin_id=ADMIN)

    assert raised.value == AppError(
        message="Hacker News needs no sign-in, which GAIA cannot connect yet",
        status_code=422,
        code="composio_toolkit_unsupported",
    )
    assert composio.created == []


async def test_an_unknown_slug_is_a_404(composio: FakeComposio) -> None:
    with pytest.raises(AppError) as raised:
        await toolkit_detail("nope")

    assert raised.value == AppError(
        message="Composio has no toolkit 'nope'",
        status_code=404,
        code="composio_toolkit_not_found",
    )


def _composio_error(
    error: type[composio_client.APIStatusError], status: int
) -> composio_client.APIStatusError:
    request = httpx.Request("POST", "https://composio.test")
    return error("bad key", response=httpx.Response(status, request=request), body=None)


async def test_a_key_composio_rejects_while_reading_a_toolkit_names_the_key(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    rejected = _composio_error(composio_client.AuthenticationError, 401)
    monkeypatch.setattr(composio, "get_toolkit", AsyncMock(side_effect=rejected))

    with pytest.raises(AppError) as raised:
        await toolkit_detail("attio")

    assert (raised.value.code, raised.value.why) == ("composio_key_rejected", "bad key")


async def test_a_key_composio_rejects_while_creating_the_auth_config_names_the_key(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    rejected = _composio_error(composio_client.AuthenticationError, 401)
    monkeypatch.setattr(composio, "create_auth_config", AsyncMock(side_effect=rejected))

    with pytest.raises(AppError) as raised:
        await enable_toolkit("attio", {}, admin_id=ADMIN)

    assert (raised.value.code, raised.value.why) == ("composio_key_rejected", "bad key")
    assert get_integration_by_id("attio") is None


async def test_an_auth_config_composio_refuses_is_a_422_with_its_reason(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _composio_error(composio_client.BadRequestError, 400)
    monkeypatch.setattr(composio, "create_auth_config", AsyncMock(side_effect=refused))

    with pytest.raises(AppError) as raised:
        await enable_toolkit("attio", {}, admin_id=ADMIN)

    assert raised.value == AppError(
        message="Composio refused to create an auth config for Attio",
        why=str(refused),
        status_code=422,
        code="composio_auth_config_rejected",
    )
    assert raised.value.__cause__ is refused


async def test_disabling_removes_the_integration_and_its_auth_config(
    composio: FakeComposio,
) -> None:
    await enable_toolkit("coda", {}, admin_id=ADMIN)

    await disable_toolkit("coda")

    assert get_integration_by_id("coda") is None
    assert "coda" not in await resolve_auth_configs()
    assert composio.store.values[auth_config_resolver.AUTH_CONFIGS_SETTING_KEY] == {}
    with pytest.raises(AppError) as raised:
        await disable_toolkit("coda")
    assert raised.value == AppError(
        message="'coda' is not a toolkit enabled on this instance",
        status_code=404,
        code="composio_toolkit_not_enabled",
    )


async def test_the_catalog_marks_each_toolkits_state_on_the_instance(
    composio: FakeComposio,
) -> None:
    await enable_toolkit("attio", {}, admin_id=ADMIN)

    page = await catalog_page("", None, 0, 50)

    states = {e.slug: (e.status, e.integration_id, e.set_up) for e in page.items}
    assert states == {
        "attio": ("enabled", "attio", True),
        "coda": ("available", None, False),
        "affinity": ("available", None, False),
        "hackernews": ("unsupported", None, False),
        "github": ("built_in", "github", False),
    }
    assert page.total == 5
    assert page.categories == ["crm"]
    assert page.composio_configured is True


async def test_the_catalog_is_empty_and_unconfigured_without_a_composio_key(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_key = AsyncMock(return_value=None)
    monkeypatch.setattr(toolkit_catalog, "resolve_provider_config", no_key)

    async with captured_wide_event() as event:
        page = await catalog_page("", None, 0, 50)

    no_key.assert_awaited_once_with("composio")
    assert page.model_dump() == {
        "composio_configured": False,
        "items": [],
        "total": 0,
        "categories": [],
    }
    assert event["composio_catalog"] == {"configured": False}


async def test_search_ranks_name_prefix_matches_first(composio: FakeComposio) -> None:
    toolkits = await toolkit_catalog.cached_toolkits()

    found = search_toolkits(toolkits, "a", None)

    assert [t.slug for t in found][:2] == ["attio", "affinity"]
    assert [t.slug for t in search_toolkits(toolkits, "hacker", None)] == ["hackernews"]
    assert search_toolkits(toolkits, "", "nothing") == []


def _toolkit(name: str, slug: str, category: str, description: str) -> ComposioToolkit:
    return ComposioToolkit(
        slug=slug,
        name=name,
        description=description,
        logo=None,
        categories=[category],
        auth_schemes=["OAUTH2"],
        composio_managed=True,
        no_auth=False,
        tools_count=1,
        triggers_count=0,
    )


def test_search_orders_prefix_then_infix_then_category_then_description_matches() -> None:
    toolkits = [
        _toolkit("Zeta", "zeta", "misc", "Talks to your CRM"),
        _toolkit("Yotta", "yotta", "CRM", "x"),
        _toolkit("Super CRM Tool", "supertool", "misc", "x"),
        _toolkit("Hub", "hubcrm", "misc", "x"),
        _toolkit("Alpha", "crmalpha", "misc", "x"),
        _toolkit("CRM One", "one", "misc", "x"),
        _toolkit("Other", "other", "misc", "x"),
    ]

    found = search_toolkits(toolkits, " CRM ", None)

    assert [t.slug for t in found] == ["crmalpha", "one", "supertool", "hubcrm", "yotta", "zeta"]


async def test_the_catalog_keeps_each_toolkits_logo_schemes_and_managed_flag(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    logo_less = CATALOG[1].model_copy(
        update={"meta": CATALOG[1].meta.model_copy(update={"logo": ""})}
    )
    monkeypatch.setattr(composio, "list_toolkits", AsyncMock(return_value=[CATALOG[0], logo_less]))

    attio, coda = await toolkit_catalog.cached_toolkits()

    assert (attio.logo, attio.auth_schemes, attio.composio_managed) == (
        "https://logos.composio.dev/api/attio",
        ["OAUTH2"],
        True,
    )
    assert (coda.logo, coda.auth_schemes, coda.composio_managed) == (None, ["API_KEY"], False)


async def test_a_key_composio_rejects_while_listing_the_catalog_names_the_key(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    rejected = _composio_error(composio_client.AuthenticationError, 401)
    monkeypatch.setattr(composio, "list_toolkits", AsyncMock(side_effect=rejected))

    with pytest.raises(AppError) as raised:
        await toolkit_catalog.cached_toolkits()

    assert (raised.value.code, raised.value.why) == ("composio_key_rejected", "bad key")


async def test_a_catalog_page_filters_by_category_and_stamps_its_counts(
    composio: FakeComposio,
) -> None:
    async with captured_wide_event() as event:
        page = await catalog_page("a", "crm", 1, 2)

    assert [e.slug for e in page.items] == ["affinity", "coda"]
    assert event["composio_catalog"] == {"total": 5, "matches": 4, "page": 2}
    assert (await catalog_page("a", "productivity", 0, 50)).items == []


async def test_a_page_cached_while_composio_creates_the_auth_config_is_dropped(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_key = MY_INTEGRATIONS_SNAPSHOT_KEY.format(user_id="u1")
    create = composio.create_auth_config

    async def create_while_a_page_loads(slug: str, options: dict[str, object]) -> str:
        await redis_cache.set(snapshot_key, "the integrations page without attio")
        return await create(slug, options)

    monkeypatch.setattr(composio, "create_auth_config", create_while_a_page_loads)

    await enable_toolkit("attio", {}, admin_id=ADMIN)

    assert await redis_cache.get(snapshot_key) is None


class FakeUserRows:
    """The user_integrations rows plus the add that writes one."""

    def __init__(self) -> None:
        self.rows: set[tuple[str, str]] = set()
        self.initial_statuses: dict[tuple[str, str], object] = {}

    async def exists(self, user_id: str, integration_id: str) -> bool:
        return (user_id, integration_id) in self.rows

    async def list_for_user(self, user_id: str) -> list[SimpleNamespace]:
        return [SimpleNamespace(integration_id=i) for u, i in sorted(self.rows) if u == user_id]

    async def user_ids_with_integration(self, integration_id: str) -> list[str]:
        return [u for u, i in sorted(self.rows) if i == integration_id]

    async def add(self, user_id: str, integration_id: str, initial_status: object) -> None:
        self.rows.add((user_id, integration_id))
        self.initial_statuses[(user_id, integration_id)] = initial_status


@dataclass
class Users:
    repository: FakeToolkitsRepository
    rows: FakeUserRows
    captured: list[tuple[object, object]]


@pytest.fixture
async def users(composio: FakeComposio, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Users]:
    repository = FakeToolkitsRepository()
    rows = FakeUserRows()
    captured: list[tuple[object, object]] = []
    monkeypatch.setattr(user_toolkits, "composio_toolkits_repository", repository)
    monkeypatch.setattr(user_toolkits, "publish_config_update", AsyncMock())
    monkeypatch.setattr(toolkit_enablement, "user_integration_repository", rows)
    monkeypatch.setattr(toolkit_enablement, "add_user_integration", rows.add)
    monkeypatch.setattr(
        toolkit_enablement, "capture", lambda user, event: captured.append((user, event))
    )
    yield Users(repository, rows, captured)
    set_user_toolkit_integrations([])


async def test_the_first_user_to_add_a_managed_toolkit_creates_its_auth_config_and_definition(
    composio: FakeComposio, users: Users
) -> None:
    added = await add_toolkit_for_user(U1, "attio")

    assert (added.integration_id, added.name, added.created_definition, added.already_added) == (
        "attio",
        "Attio",
        True,
        False,
    )
    assert composio.created == [
        ("attio", {"type": "use_composio_managed_auth", "name": "GAIA Attio"})
    ]
    assert users.repository.docs["attio"].auth_config_id == "ac_attio"
    assert users.repository.docs["attio"].created_by == U1
    integration = get_integration_by_id("attio")
    assert integration is not None and integration.origin == "user"
    assert users.rows.rows == {(U1, "attio")}
    assert users.rows.initial_statuses == {(U1, "attio"): IntegrationStatus.CREATED}
    composio.index_toolkit_tools.assert_called_once_with(integration)


async def test_a_second_user_adds_the_same_toolkit_without_a_second_auth_config(
    composio: FakeComposio, users: Users
) -> None:
    await add_toolkit_for_user(U1, "attio")
    composio.index_toolkit_tools.reset_mock()

    second = await add_toolkit_for_user(U2, "Attio")

    assert (second.created_definition, second.already_added) == (False, False)
    assert len(composio.created) == 1
    assert users.rows.rows == {(U1, "attio"), (U2, "attio")}
    composio.index_toolkit_tools.assert_not_called()
    assert users.captured[-1] == (
        UserId(U2),
        IntegrationToolkitAdded(toolkit="attio", composio_managed=True, created_definition=False),
    )


async def test_adding_what_the_user_already_has_changes_and_captures_nothing(
    composio: FakeComposio, users: Users
) -> None:
    await add_toolkit_for_user(U1, "attio")
    users.captured.clear()

    again = await add_toolkit_for_user(U1, "attio")

    assert again == AddedToolkit("attio", "Attio", False, already_added=True)
    assert len(composio.created) == 1
    assert users.captured == []


async def test_a_user_who_loses_the_definition_race_adopts_the_winners_and_leaves_an_orphan(
    composio: FakeComposio, users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    winner = ComposioToolkitDoc(
        **toolkit_enablement._toolkit_record(
            (await toolkit_catalog.cached_toolkits())[0], "OAUTH2"
        ).model_dump(),
        auth_config_id="ac_winner",
        created_by=U0,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    users.repository.docs["attio"] = winner
    monkeypatch.setattr(
        toolkit_enablement, "get_integration_by_id", _hide_until_defined(get_integration_by_id)
    )

    async with captured_wide_event() as event:
        added = await add_toolkit_for_user(U1, "attio")

    assert added.created_definition is False
    assert users.repository.docs["attio"].auth_config_id == "ac_winner"
    assert any("ac_attio" in str(w) for w in event["warnings"])
    composio.index_toolkit_tools.assert_not_called()
    assert users.captured[-1][1] == IntegrationToolkitAdded(
        toolkit="attio", composio_managed=True, created_definition=False
    )


def _hide_until_defined(
    real: Callable[[str], OAuthIntegration | None],
) -> Callable[[str], OAuthIntegration | None]:
    """Make the first lookup miss, as it does for a user whose pod has not seen the winner's save yet."""
    misses = iter([True])

    def lookup(integration_id: str) -> OAuthIntegration | None:
        return None if next(misses, False) else real(integration_id)

    return lookup


async def test_a_toolkit_the_user_has_their_own_key_for_is_added_with_no_credential_of_ours(
    composio: FakeComposio, users: Users
) -> None:
    added = await add_toolkit_for_user(U1, "coda")

    assert added.integration_id == "coda"
    assert composio.created == [
        ("coda", {"type": "use_custom_auth", "auth_scheme": "API_KEY", "name": "GAIA Coda"})
    ]
    assert users.rows.rows != set()


async def test_a_toolkit_needing_instance_credentials_is_refused_and_creates_nothing(
    composio: FakeComposio, users: Users
) -> None:
    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "affinity")

    assert raised.value == AppError(
        message="Affinity needs credentials that only an instance admin can provide",
        fix="Ask an instance admin to enable it in Settings > Integrations setup",
        status_code=422,
        code="composio_toolkit_needs_credentials",
    )
    assert composio.created == []
    assert users.rows.rows == set()
    assert users.captured == []


async def test_a_toolkit_needing_instance_credentials_names_the_mcp_route_on_cloud(
    composio: FakeComposio, users: Users
) -> None:
    cloud = SimpleNamespace(
        deployment=SimpleNamespace(
            instance_toolkits=False, kind=SimpleNamespace(value="production")
        )
    )
    with (
        patch.object(toolkit_enablement, "settings", cloud),
        pytest.raises(AppError) as raised,
    ):
        await add_toolkit_for_user(U1, "affinity")

    assert raised.value == AppError(
        message="Affinity isn't available as a built-in integration",
        fix=(
            "Search for its official MCP server endpoint and connect that instead; "
            "if you can't find one, ask the user for the link"
        ),
        status_code=422,
        code="composio_toolkit_needs_credentials",
    )
    assert composio.created == []


async def test_a_toolkit_with_no_sign_in_scheme_is_refused_as_needing_credentials(
    composio: FakeComposio, users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(RETRIEVED, "coda", _retrieved(managed=[], mode="NO_AUTH"))

    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "coda")

    assert raised.value.code == "composio_toolkit_needs_credentials"
    assert composio.created == []


async def test_a_built_in_toolkit_is_refused_with_its_built_in_id(
    composio: FakeComposio, users: Users
) -> None:
    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "GitHub")

    assert raised.value == AppError(
        message="GitHub is built into GAIA",
        fix="Connect it with its built-in id 'github'",
        status_code=422,
        code="composio_toolkit_built_in",
    )
    assert composio.created == []
    assert users.rows.rows == set()


async def test_an_unknown_toolkit_is_a_404(composio: FakeComposio, users: Users) -> None:
    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "nope")

    assert raised.value == AppError(
        message="Composio has no toolkit 'nope'",
        status_code=404,
        code="composio_toolkit_not_found",
    )


async def test_a_user_at_the_cap_cannot_add_another_toolkit(
    composio: FakeComposio, users: Users
) -> None:
    owned = [
        ToolkitRecord(slug=f"tk{n}", name=f"Tk{n}", description="d", auth_scheme="OAUTH2")
        for n in range(MAX_USER_ADDED_TOOLKITS)
    ]
    set_user_toolkit_integrations([build_toolkit_integration(r, origin="user") for r in owned])
    users.rows.rows = {(U1, r.slug) for r in owned}

    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "attio")

    assert raised.value == AppError(
        message=f"You can add up to {MAX_USER_ADDED_TOOLKITS} toolkits of your own",
        fix="Disconnect one you no longer use, then add this one again",
        status_code=422,
        code="composio_toolkit_limit_reached",
    )
    assert composio.created == []
    assert (U1, "attio") not in users.rows.rows


def _own_toolkits(count: int) -> list[ToolkitRecord]:
    return [
        ToolkitRecord(slug=f"tk{n}", name=f"Tk{n}", description="d", auth_scheme="OAUTH2")
        for n in range(count)
    ]


async def test_a_user_one_below_the_cap_can_still_add_a_toolkit(
    composio: FakeComposio, users: Users
) -> None:
    owned = _own_toolkits(MAX_USER_ADDED_TOOLKITS - 1)
    set_user_toolkit_integrations([build_toolkit_integration(r, origin="user") for r in owned])
    users.rows.rows = {(U1, r.slug) for r in owned}

    added = await add_toolkit_for_user(U1, "attio")

    assert added.created_definition is True
    assert (U1, "attio") in users.rows.rows


async def test_a_user_at_the_cap_cannot_join_a_toolkit_another_user_defined(
    composio: FakeComposio, users: Users
) -> None:
    owned = _own_toolkits(MAX_USER_ADDED_TOOLKITS)
    attio = ToolkitRecord(slug="attio", name="Attio", description="d", auth_scheme="OAUTH2")
    set_user_toolkit_integrations(
        [build_toolkit_integration(r, origin="user") for r in [*owned, attio]]
    )
    users.rows.rows = {(U1, r.slug) for r in owned}

    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "attio")

    assert raised.value.code == "composio_toolkit_limit_reached"
    assert (U1, "attio") not in users.rows.rows


async def test_a_user_at_the_cap_can_still_add_a_toolkit_the_admin_enabled(
    composio: FakeComposio, users: Users
) -> None:
    await enable_toolkit("attio", {}, admin_id=ADMIN)
    owned = _own_toolkits(MAX_USER_ADDED_TOOLKITS)
    set_user_toolkit_integrations([build_toolkit_integration(r, origin="user") for r in owned])
    users.rows.rows = {(U1, r.slug) for r in owned}

    added = await add_toolkit_for_user(U1, "attio")

    assert (added.integration_id, added.already_added) == ("attio", False)
    assert (U1, "attio") in users.rows.rows


async def test_a_built_in_is_recognised_by_its_composio_toolkit_not_only_its_id(
    composio: FakeComposio, users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    cal = _item("cal", "Cal.com", managed=True, schemes=["OAUTH2"])
    monkeypatch.setattr(composio, "list_toolkits", AsyncMock(return_value=[*CATALOG, cal]))

    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "cal")

    assert raised.value.code == "composio_toolkit_built_in"
    assert raised.value.fix == "Connect it with its built-in id 'calcom'"


async def test_a_composio_refusal_while_a_user_adds_a_toolkit_names_the_toolkit(
    composio: FakeComposio, users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _composio_error(composio_client.BadRequestError, 400)
    monkeypatch.setattr(composio, "create_auth_config", AsyncMock(side_effect=refused))

    with pytest.raises(AppError) as raised:
        await add_toolkit_for_user(U1, "attio")

    assert raised.value.message == "Composio refused to create an auth config for Attio"
    assert users.rows.rows == set()


async def test_a_toolkit_that_does_not_load_after_it_was_saved_fails_loudly(
    composio: FakeComposio, users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(toolkit_enablement, "get_integration_by_id", lambda _slug: None)

    with pytest.raises(RuntimeError, match="Toolkit 'attio' was saved but did not load"):
        await add_toolkit_for_user(U1, "attio")


async def test_the_cap_counts_only_toolkits_the_user_added_themselves(
    composio: FakeComposio, users: Users
) -> None:
    users.rows.rows = {(U1, "github")} | {(U1, f"mcp{n}") for n in range(30)}

    added = await add_toolkit_for_user(U1, "attio")

    assert added.created_definition is True


async def test_an_instance_enabled_toolkit_gets_the_user_a_row_and_no_definition(
    composio: FakeComposio, users: Users
) -> None:
    await enable_toolkit("attio", {}, admin_id=ADMIN)
    composio.created.clear()
    composio.index_toolkit_tools.reset_mock()

    added = await add_toolkit_for_user(U1, "attio")

    assert (added.created_definition, added.already_added) == (False, False)
    assert composio.created == []
    assert users.repository.docs == {}
    assert users.rows.rows == {(U1, "attio")}
    composio.index_toolkit_tools.assert_not_called()


async def test_adding_is_captured_for_the_user_only_after_it_succeeded(
    composio: FakeComposio, users: Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add_toolkit_for_user(U1, "attio")

    assert users.captured == [
        (
            UserId(U1),
            IntegrationToolkitAdded(
                toolkit="attio", composio_managed=True, created_definition=True
            ),
        )
    ]
    users.captured.clear()
    monkeypatch.setattr(
        toolkit_enablement, "add_user_integration", AsyncMock(side_effect=RuntimeError("db down"))
    )

    with pytest.raises(RuntimeError):
        await add_toolkit_for_user(U2, "attio")

    assert users.captured == []


async def test_an_admin_enabling_a_user_added_toolkit_takes_it_over_and_keeps_its_auth_config(
    composio: FakeComposio, users: Users
) -> None:
    await add_toolkit_for_user(U1, "attio")
    composio.created.clear()

    result = await enable_toolkit("attio", {}, admin_id=ADMIN)

    assert (result.auth_config_id, result.origin) == ("ac_attio", "instance")
    assert composio.created == []
    assert users.repository.docs == {}
    integration = get_integration_by_id("attio")
    assert integration is not None and integration.origin == "instance"
    assert (await resolve_auth_configs())["attio"].auth_config_id == "ac_attio"
    assert users.rows.rows == {(U1, "attio")}


async def test_an_admin_bringing_their_own_credentials_replaces_the_auth_config_and_logs_the_rows(
    composio: FakeComposio, users: Users
) -> None:
    affinity = ToolkitRecord(
        slug="affinity", name="Affinity", description="d", auth_scheme="OAUTH2"
    )
    users.repository.docs["affinity"] = ComposioToolkitDoc(
        **affinity.model_dump(),
        auth_config_id="ac_user_affinity",
        created_by=U0,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    await user_toolkits.load_user_toolkits()
    users.rows.rows = {(U1, "affinity"), (U2, "affinity")}

    async with captured_wide_event() as event:
        result = await enable_toolkit(
            "affinity", {"client_id": "id", "client_secret": "s"}, admin_id=ADMIN
        )

    assert result.auth_config_id == "ac_affinity"
    assert len(composio.created) == 1
    assert users.repository.docs == {}
    assert event["composio_toolkit_takeover"] == {
        "slug": "affinity",
        "user_rows": 2,
        "reused_auth_config": False,
    }


async def test_enabling_a_toolkit_is_captured_by_the_service_for_the_admin(
    composio: FakeComposio, users: Users
) -> None:
    await enable_toolkit("attio", {}, admin_id=ADMIN)
    await enable_toolkit("github", {}, admin_id=ADMIN)

    assert users.captured == [
        (
            UserId(ADMIN),
            IntegrationToolkitEnabled(toolkit="attio", origin="instance", composio_managed=True),
        ),
        (
            UserId(ADMIN),
            IntegrationToolkitEnabled(toolkit="github", origin="code", composio_managed=True),
        ),
    ]


async def test_a_refused_enable_captures_nothing(composio: FakeComposio, users: Users) -> None:
    with pytest.raises(AppError):
        await enable_toolkit("hackernews", {}, admin_id=ADMIN)

    assert users.captured == []


@pytest.mark.parametrize(
    ("managed", "schemes", "no_auth", "expected"),
    [
        (True, ["OAUTH2"], False, True),
        (False, ["API_KEY"], False, True),
        (False, ["OAUTH2", "BASIC"], False, True),
        (False, ["DCR_OAUTH"], False, True),
        (False, ["OAUTH2"], False, False),
        (False, ["S2S_OAUTH2"], False, False),
        (True, ["OAUTH2"], True, False),
    ],
)
def test_a_toolkit_is_addable_unless_it_needs_an_app_or_credential_of_ours(
    managed: bool, schemes: list[str], no_auth: bool, expected: bool
) -> None:
    toolkit = _toolkit("X", "x", "misc", "d").model_copy(
        update={"composio_managed": managed, "auth_schemes": schemes, "no_auth": no_auth}
    )

    assert addable_without_credentials(toolkit) is expected


@pytest.mark.parametrize(
    ("managed", "schemes", "expected"),
    [
        (True, ["OAUTH2"], False),
        (False, ["DCR_OAUTH", "API_KEY"], False),
        (False, ["API_KEY"], True),
    ],
)
def test_only_an_app_with_no_sign_in_page_asks_for_the_users_key(
    managed: bool, schemes: list[str], expected: bool
) -> None:
    toolkit = _toolkit("Acme", "acme", "crm", "Acme.").model_copy(
        update={"composio_managed": managed, "auth_schemes": schemes}
    )

    assert takes_users_key(toolkit) is expected


async def test_an_app_whose_outside_logo_is_no_good_is_listed_with_gaias_own(
    composio: FakeComposio, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        composio,
        "list_toolkits",
        AsyncMock(return_value=[_item("44API", "44API", managed=True, schemes=["OAUTH2"])]),
    )

    assert [t.logo for t in await toolkit_catalog.cached_toolkits()] == ["/images/apps/44api.webp"]
