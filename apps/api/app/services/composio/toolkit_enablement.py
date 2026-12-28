"""Enable a Composio toolkit on this instance: create its auth config and wire it in.

A toolkit GAIA defines in code gets the auth config stored under that
integration, which replaces creating one by hand in the Composio dashboard.
Any other toolkit is also stored as an instance toolkit, so it joins the
integration catalog with generic config.

A user can also add a toolkit that needs no credential of ours to their own account;
the first adder creates one shared definition, and an admin enabling the same
toolkit later takes that definition over.
"""

from dataclasses import dataclass
from typing import Literal, cast

import composio_client
from composio_client.types.auth_config_create_params import (
    AuthConfig,
    AuthConfigUnionMember0,
    AuthConfigUnionMember1,
)
from composio_client.types.toolkit_retrieve_response import ToolkitRetrieveResponse

from app.agents.tools.core.registry import get_tool_registry
from app.config.oauth_config import OAUTH_INTEGRATIONS, get_integration_by_id
from app.config.settings import settings
from app.constants.cache import ALL_USERS_TOOLS_CACHE_PATTERN
from app.constants.integrations import (
    COMPOSIO_SELF_SERVE_SCHEMES,
    MAX_USER_ADDED_TOOLKITS,
    IntegrationStatus,
)
from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.db.unit_of_work import unit_of_work
from app.decorators.caching import CacheInvalidator
from app.models.composio_toolkit_models import ToolkitRecord
from app.models.oauth_models import OAuthIntegration
from app.schemas.integrations.composio_setup import (
    ComposioAuthField,
    ComposioCatalogEntry,
    ComposioToolkit,
    ComposioToolkitDetailResponse,
    EnableComposioToolkitResponse,
)
from app.services.analytics_service import capture
from app.services.composio.auth_config_resolver import (
    remove_stored_auth_config,
    set_stored_auth_config,
)
from app.services.composio.auth_config_setup import composio_key_rejected
from app.services.composio.composio_service import get_composio_service
from app.services.composio.instance_toolkits import (
    remove_toolkit,
    save_toolkit,
)
from app.services.composio.toolkit_catalog import (
    annotate,
    cached_toolkits,
    find_toolkit,
    primary_category,
)
from app.services.composio.user_toolkits import delete_user_toolkit, save_user_toolkit
from app.services.integrations.user_integrations import add_user_integration
from app.utils.background_tasks import IfCut, spawn_background_task
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationToolkitAdded,
    IntegrationToolkitEnabled,
)
from shared.py.wide_events import log

_NO_AUTH = "NO_AUTH"
_PREFERRED_MANAGED_SCHEME = "OAUTH2"


@dataclass(frozen=True, slots=True)
class AuthPlan:
    """How GAIA will create a toolkit's auth config; scheme None means it cannot."""

    scheme: str | None
    composio_managed: bool
    fields: list[ComposioAuthField]


def plan_auth(toolkit: ToolkitRetrieveResponse) -> AuthPlan:
    """Prefer Composio's own app, then a sign-in that needs nothing from GAIA, then the first there is, with its fields."""
    managed = toolkit.composio_managed_auth_schemes or []
    if managed:
        scheme = _PREFERRED_MANAGED_SCHEME if _PREFERRED_MANAGED_SCHEME in managed else managed[0]
        return AuthPlan(scheme=scheme, composio_managed=True, fields=[])
    details = [d for d in toolkit.auth_config_details or [] if d.mode != _NO_AUTH]
    self_serve = {d.mode: d for d in details if not d.fields.auth_config_creation.required}
    detail = next(
        (self_serve[scheme] for scheme in COMPOSIO_SELF_SERVE_SCHEMES if scheme in self_serve),
        details[0] if details else None,
    )
    if detail is None:
        return AuthPlan(scheme=None, composio_managed=False, fields=[])
    creation = detail.fields.auth_config_creation
    fields = [
        ComposioAuthField(
            name=f.name,
            display_name=f.display_name,
            description=f.description,
            required=required,
            is_secret=bool(f.is_secret),
        )
        for required, group in ((True, creation.required), (False, creation.optional))
        for f in group
    ]
    return AuthPlan(scheme=detail.mode, composio_managed=False, fields=fields)


def _auth_label(name: str) -> str:
    return f"GAIA {name}"


def toolkit_credentials_refusal(toolkit_name: str) -> AppError:
    """Return the one refusal for a toolkit this deployment cannot supply credentials for.

    Self-host has an admin surface that can hold them; cloud does not, so cloud is
    pointed at the app's MCP server instead. Both the user-add service and the
    connect-by-name resolver raise this, so the copy cannot drift between them.
    """
    admin_managed = settings.deployment.instance_toolkits
    log.warning(
        f"{LogTag.COMPOSIO} Toolkit needs credentials this deployment cannot supply",
        toolkit=toolkit_name,
        deployment=settings.deployment.kind.value,
        code="composio_toolkit_needs_credentials",
    )
    if admin_managed:
        return AppError(
            message=f"{toolkit_name} needs credentials that only an instance admin can provide",
            fix="Ask an instance admin to enable it in Settings > Integrations setup",
            status_code=422,
            code="composio_toolkit_needs_credentials",
        )
    return AppError(
        message=f"{toolkit_name} isn't available as a built-in integration",
        fix=(
            "Search for its official MCP server endpoint and connect that instead; "
            "if you can't find one, ask the user for the link"
        ),
        status_code=422,
        code="composio_toolkit_needs_credentials",
    )


def _auth_options(name: str, plan: AuthPlan, credentials: dict[str, str]) -> AuthConfig:
    if plan.composio_managed:
        return AuthConfigUnionMember0(type="use_composio_managed_auth", name=_auth_label(name))
    missing = [
        f.display_name
        for f in plan.fields
        if f.required and not credentials.get(f.name, "").strip()
    ]
    if missing:
        raise AppError(
            message=f"{name} needs {', '.join(missing)} to create its auth config",
            fix="Fill in every required field and enable it again",
            status_code=422,
            code="composio_auth_fields_missing",
            public={"missing_fields": missing},
        )
    known = {f.name for f in plan.fields}
    supplied = {k: v.strip() for k, v in credentials.items() if k in known and v.strip()}
    options: dict[str, object] = {
        "type": "use_custom_auth",
        "auth_scheme": plan.scheme,
        "name": _auth_label(name),
    }
    if supplied:
        options["credentials"] = supplied
    # plan.scheme is a Composio auth_config_details mode, so a member of the Literal;
    # credentials beyond the TypedDict's scopes are stored as sent (verified live).
    return cast(AuthConfigUnionMember1, options)


async def _entry(slug: str) -> ComposioCatalogEntry:
    summary = next((t for t in await cached_toolkits() if t.slug == slug), None)
    if summary is None:
        raise AppError(
            message=f"Composio has no toolkit {slug!r}",
            status_code=404,
            code="composio_toolkit_not_found",
        )
    return (await annotate([summary]))[0]


async def _retrieve(slug: str) -> ToolkitRetrieveResponse:
    try:
        return await get_composio_service().get_toolkit(slug)
    except composio_client.AuthenticationError as e:
        raise composio_key_rejected(e) from e


async def toolkit_detail(slug: str) -> ComposioToolkitDetailResponse:
    """Return how enabling the toolkit authenticates and which values it needs."""
    entry = await _entry(slug)
    plan = plan_auth(await _retrieve(slug))
    return ComposioToolkitDetailResponse(
        toolkit=entry,
        auth_scheme=plan.scheme,
        composio_managed=plan.composio_managed,
        fields=plan.fields,
    )


def _code_integration(slug: str) -> OAuthIntegration | None:
    return next(
        (
            i
            for i in OAUTH_INTEGRATIONS
            if i.id == slug or (i.composio_config and i.composio_config.toolkit.lower() == slug)
        ),
        None,
    )


async def _create_auth_config(slug: str, name: str, options: AuthConfig) -> str:
    try:
        return await get_composio_service().create_auth_config(slug, options)
    except composio_client.AuthenticationError as e:
        raise composio_key_rejected(e) from e
    except composio_client.BadRequestError as e:
        raise AppError(
            message=f"Composio refused to create an auth config for {name}",
            why=str(e),
            status_code=422,
            code="composio_auth_config_rejected",
        ) from e


def _toolkit_record(toolkit: ComposioToolkit, auth_scheme: str) -> ToolkitRecord:
    return ToolkitRecord(
        slug=toolkit.slug,
        name=toolkit.name,
        description=toolkit.description,
        logo=toolkit.logo,
        category=primary_category(toolkit),
        auth_scheme=auth_scheme,
    )


def _user_definition(slug: str) -> OAuthIntegration | None:
    integration = get_integration_by_id(slug)
    return integration if integration is not None and integration.origin == "user" else None


@CacheInvalidator(key=ALL_USERS_TOOLS_CACHE_PATTERN)
async def enable_toolkit(
    slug: str, credentials: dict[str, str], *, admin_id: str
) -> EnableComposioToolkitResponse:
    """Create the toolkit's auth config and make it connectable on this instance.

    A toolkit a user already added takes the admin's place: the user definition is
    dropped, and its auth config is reused when Composio manages the sign-in, so
    those users' connections survive.
    """
    entry = await _entry(slug)
    plan = plan_auth(await _retrieve(slug))
    if plan.scheme is None:
        raise AppError(
            message=f"{entry.name} needs no sign-in, which GAIA cannot connect yet",
            status_code=422,
            code="composio_toolkit_unsupported",
        )
    code_integration = _code_integration(slug)
    user_definition = None if code_integration else _user_definition(slug)
    reusable = (
        user_definition.composio_config.auth_config_id
        if user_definition and user_definition.composio_config and plan.composio_managed
        else None
    )
    auth_config_id = reusable or await _create_auth_config(
        slug, entry.name, _auth_options(entry.name, plan, credentials)
    )

    scheme = plan.scheme

    @unit_of_work
    async def enable() -> OAuthIntegration:
        if code_integration is not None:
            await set_stored_auth_config(code_integration.id, auth_config_id)
            return code_integration
        if user_definition is not None:
            log.set_ns(
                "composio_toolkit_takeover",
                slug=slug,
                user_rows=len(await user_integration_repository.user_ids_with_integration(slug)),
                reused_auth_config=reusable is not None,
            )
            await delete_user_toolkit(slug)
        saved = await save_toolkit(_toolkit_record(entry, scheme))
        await set_stored_auth_config(saved.id, auth_config_id)
        return saved

    integration = await enable()
    origin: Literal["code", "instance"] = "code" if code_integration is not None else "instance"
    if code_integration is None:
        spawn_background_task(_index_toolkit_tools(integration), if_cut=IfCut.LOST)
    log.set_ns(
        "composio_toolkit",
        slug=slug,
        integration_id=integration.id,
        origin=origin,
        composio_managed=plan.composio_managed,
        auth_scheme=plan.scheme,
    )
    capture(
        UserId(admin_id),
        IntegrationToolkitEnabled(
            toolkit=slug, origin=origin, composio_managed=plan.composio_managed
        ),
    )
    return EnableComposioToolkitResponse(
        integration_id=integration.id,
        auth_config_id=auth_config_id,
        origin=origin,
        composio_managed=plan.composio_managed,
    )


@dataclass(frozen=True, slots=True)
class AddedToolkit:
    """The integration a user's add resolved to, and what the add did."""

    integration_id: str
    name: str
    created_definition: bool
    already_added: bool


async def _refuse_over_user_cap(user_id: str) -> None:
    rows = await user_integration_repository.list_for_user(user_id)
    added = sum(
        1
        for row in rows
        if (i := get_integration_by_id(row.integration_id)) is not None and i.origin == "user"
    )
    if added >= MAX_USER_ADDED_TOOLKITS:
        raise AppError(
            message=f"You can add up to {MAX_USER_ADDED_TOOLKITS} toolkits of your own",
            fix="Disconnect one you no longer use, then add this one again",
            status_code=422,
            code="composio_toolkit_limit_reached",
        )


async def _define_user_toolkit(
    user_id: str, toolkit: ComposioToolkit
) -> tuple[OAuthIntegration, bool]:
    """Create the shared definition for a toolkit that needs no credential of ours; return it and whether this call made it."""
    plan = plan_auth(await _retrieve(toolkit.slug))
    if plan.scheme is None or any(field.required for field in plan.fields):
        raise toolkit_credentials_refusal(toolkit.name)
    auth_config_id = await _create_auth_config(
        toolkit.slug, toolkit.name, _auth_options(toolkit.name, plan, {})
    )
    outcome = await save_user_toolkit(
        _toolkit_record(toolkit, plan.scheme), auth_config_id=auth_config_id, created_by=user_id
    )
    if not outcome.created:
        log.warning(
            f"{LogTag.COMPOSIO} Another user defined the toolkit first; the auth config created here is orphaned",
            toolkit=toolkit.slug,
            orphaned_auth_config_id=auth_config_id,
            adopted_auth_config_id=outcome.doc.auth_config_id,
        )
    integration = get_integration_by_id(toolkit.slug)
    if integration is None:
        raise RuntimeError(f"Toolkit {toolkit.slug!r} was saved but did not load")
    return integration, outcome.created


async def add_toolkit_for_user(user_id: str, slug: str) -> AddedToolkit:
    """Add a Composio toolkit to the user's own account, defining it for everyone on first use."""
    toolkit = await find_toolkit(slug)
    if toolkit is None:
        raise AppError(
            message=f"Composio has no toolkit {slug!r}",
            status_code=404,
            code="composio_toolkit_not_found",
        )
    built_in = _code_integration(toolkit.slug)
    if built_in is not None:
        raise AppError(
            message=f"{toolkit.name} is built into GAIA",
            fix=f"Connect it with its built-in id {built_in.id!r}",
            status_code=422,
            code="composio_toolkit_built_in",
        )
    integration = get_integration_by_id(toolkit.slug)
    if integration is not None and await user_integration_repository.exists(
        user_id, integration.id
    ):
        return AddedToolkit(integration.id, integration.name, False, already_added=True)
    if integration is None or integration.origin == "user":
        await _refuse_over_user_cap(user_id)
    known = integration

    @unit_of_work
    async def add() -> tuple[OAuthIntegration, bool]:
        added, created = (known, False) if known else await _define_user_toolkit(user_id, toolkit)
        await add_user_integration(user_id, added.id, initial_status=IntegrationStatus.CREATED)
        return added, created

    integration, created_definition = await add()
    if created_definition:
        spawn_background_task(_index_toolkit_tools(integration), if_cut=IfCut.LOST)
    capture(
        UserId(user_id),
        IntegrationToolkitAdded(
            toolkit=integration.id,
            composio_managed=toolkit.composio_managed,
            created_definition=created_definition,
        ),
    )
    return AddedToolkit(integration.id, integration.name, created_definition, already_added=False)


@CacheInvalidator(key=ALL_USERS_TOOLS_CACHE_PATTERN)
@unit_of_work
async def disable_toolkit(slug: str) -> None:
    """Remove a toolkit the admin enabled; its Composio auth config is left in their project."""
    if not await remove_toolkit(slug):
        raise AppError(
            message=f"{slug!r} is not a toolkit enabled on this instance",
            status_code=404,
            code="composio_toolkit_not_enabled",
        )
    await remove_stored_auth_config(slug)


async def _index_toolkit_tools(integration: OAuthIntegration) -> None:
    """Index the toolkit's tools for retrieval; the index is shared, so one pod does it."""
    registry = await get_tool_registry()
    indexed = await registry.populate_provider_catalog([integration])
    log.info(
        f"{LogTag.TOOL} Indexed an enabled Composio toolkit",
        integration_id=integration.id,
        tool_count=indexed,
    )
