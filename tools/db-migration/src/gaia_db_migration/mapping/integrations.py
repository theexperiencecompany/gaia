"""Integrations: the platform registry, custom integrations with tools, platform tool lists, user records.

Every integration id a row names must be registered first: the platform rows (the code catalogue
and the source's toolkits) are seeded after the truncate, and a retired spelling is rewritten to
the id it was renamed to. A record or tool list naming an id with neither row is quarantined.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from pydantic import BaseModel
from pymongo.database import Database

from app.config.oauth_config import OAUTH_INTEGRATIONS, canonical_integration_id
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import account_values, user_integration_repository
from app.helpers.integration_helpers import dedup_server_url_key
from app.models.composio_toolkit_models import ComposioToolkitDoc, ToolkitRecord
from app.models.integration_models import (
    Integration,
    StoredIntegrationTool,
    UserIntegrationDocument,
)
from app.models.oauth_models import OAuthIntegration
from app.services.composio.instance_toolkits import TOOLKITS_SETTING_KEY, build_toolkit_integration
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.fidelity import UnfaithfulParseError, as_stored, canonical, parse
from gaia_db_migration.mapping.keys import INTEGRATIONS, USERS
from gaia_db_migration.normalise import drop_fields
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    Moved,
    Normaliser,
    OnMissing,
    Quarantined,
    Reference,
    Row,
    Superseded,
    TableRows,
)

#: A custom integration has a managed_by; a platform integration's stored tool list has not.
FULL = {"managed_by": {"$exists": True}}
STUB = {"managed_by": {"$exists": False}}
MCP_CONFIG = "mcp_config"
NORMALIZED = "server_url_normalized"
CUSTOM = "custom"


class ToolsStub(BaseModel):
    """A platform integration's stored tool list: integration_tools rows under its seeded row."""

    integration_id: str
    tools: list[StoredIntegrationTool]


def tool_rows(integration_id: str, tools: Sequence[StoredIntegrationTool]) -> list[Row]:
    """Return integration_tools rows in their stored order (the repository's _replace_tools shape)."""
    return [
        {
            "integration_id": integration_id,
            "position": position,
            "name": tool.name,
            "description": tool.description,
        }
        for position, tool in enumerate(tools)
    ]


def platform_integrations(source: Database[RawDocument]) -> list[OAuthIntegration]:
    """Return every integration defined outside the table: the code catalogue, then the source's toolkits.

    A toolkit the catalogue (or an instance toolkit) already defines is the earlier entry's id,
    as the app's toolkit loaders resolve it.
    """
    settings = source["instance_settings"].find_one({"key": TOOLKITS_SETTING_KEY})
    instance = [
        build_toolkit_integration(ToolkitRecord.model_validate(record), origin="instance")
        for _, record in sorted(((settings or {}).get("value") or {}).items())
    ]
    user = [
        build_toolkit_integration(
            ComposioToolkitDoc.model_validate({k: v for k, v in doc.items() if k != "_id"}),
            origin="user",
            auth_config_id=doc.get("auth_config_id"),
        )
        for doc in source["composio_toolkits"].find().sort("slug", 1)
    ]
    registered: dict[str, OAuthIntegration] = {}
    for integration in (*OAUTH_INTEGRATIONS, *instance, *user):
        registered.setdefault(integration.id, integration)
    return list(registered.values())


def current_spelling(document: RawDocument) -> RawDocument:
    """Rewrite a retired integration id to the id it was renamed to."""
    current = canonical_integration_id(str(document["integration_id"]))
    if current == document["integration_id"]:
        return document
    return {**document, "integration_id": current}


def records_under_current_spelling(source: Database[RawDocument]) -> Normaliser:
    """Rewrite a record's retired spelling; drop it when its user also holds the current id."""
    retired = {
        legacy: integration.id
        for integration in OAUTH_INTEGRATIONS
        for legacy in integration.legacy_ids
    }
    held = {
        (str(doc["user_id"]), str(doc["integration_id"]))
        for doc in source["user_integrations"].find(
            {"integration_id": {"$in": sorted(set(retired.values()))}},
            {"user_id": 1, "integration_id": 1},
        )
    }

    def superseded_spelling(document: RawDocument) -> RawDocument:
        current = retired.get(str(document["integration_id"]))
        if current is not None and (str(document["user_id"]), current) in held:
            raise Superseded(f"user_integrations already holds the current id {current}")
        return current_spelling(document)

    return superseded_spelling


def integration_tools(doc: Integration, _row: Row) -> TableRows:
    return {"integration_tools": tool_rows(doc.integration_id, doc.tools or [])}


def refuse_public_without_slug(document: RawDocument) -> RawDocument:
    """Refuse a public integration with no slug: ensure_unique_slug needs the loaded rows (OPEN)."""
    if document.get("is_public") and not document.get("slug"):
        raise Quarantined("slug: a public integration without one needs ensure_unique_slug")
    return document


def server_url_dedup_keys(source: Database[RawDocument]) -> Normaliser:
    """Give each custom MCP without server_url_normalized its key; the oldest per creator and key wins."""
    owners: dict[tuple[object, str], tuple[datetime, object]] = {}
    missing: dict[object, str] = {}
    for doc in source["integrations"].find(
        {"source": CUSTOM, f"{MCP_CONFIG}.server_url": {"$exists": True}}
    ):
        config = doc[MCP_CONFIG]
        key = config.get(NORMALIZED) or dedup_server_url_key(config.get("server_url"))
        if key is None:
            continue
        created = doc.get("created_at") or datetime.min.replace(tzinfo=UTC)
        slot = (doc.get("created_by"), key)
        if slot not in owners or (created, doc["_id"]) < owners[slot]:
            owners[slot] = (created, doc["_id"])
        if config.get(NORMALIZED) is None:
            missing[doc["_id"]] = key
    winners = {owner_id for _, owner_id in owners.values()}

    def server_url_key(document: RawDocument) -> RawDocument:
        key = missing.get(document["_id"])
        if key is None or document["_id"] not in winners:
            return document
        return {**document, MCP_CONFIG: {**document[MCP_CONFIG], NORMALIZED: key}}

    return server_url_key


def refuse_legacy_connected_account(document: RawDocument) -> RawDocument:
    """Refuse a pre-multi-account record: its connected_account_id must become an account first."""
    if document.get("connected_account_id") is not None:
        raise Quarantined("connected_account_id: a pre-multi-account record")
    return document


def integration_accounts(doc: UserIntegrationDocument, _row: Row) -> TableRows:
    return {
        "user_integration_accounts": [
            {
                "user_id": doc.user_id,
                "integration_id": doc.integration_id,
                "position": position,
                **account_values(account),
            }
            for position, account in enumerate(doc.accounts)
        ]
    }


def _stub(document: RawDocument) -> ToolsStub:
    fields = {key: value for key, value in document.items() if key != "_id"}
    try:
        return parse(ToolsStub, fields)
    except UnfaithfulParseError as error:
        raise Quarantined("; ".join(f"{f.path}: {f.reason}" for f in error.findings)) from None


def _move_stub(document: RawDocument) -> Moved:
    stub = _stub(document)
    return Moved(
        key=stub.integration_id,
        rows={"integration_tools": tool_rows(stub.integration_id, stub.tools)},
    )


def _expect_stub(document: RawDocument) -> tuple[str, object]:
    stub = _stub(document)
    return stub.integration_id, canonical(as_stored(stub.tools))


async def _read_stubs(keys: Sequence[str]) -> Mapping[str, object]:
    return {key: canonical(as_stored(await integration_repository.get_tools(key))) for key in keys}


#: The top-level copy of mcp_config's auth flags; the model now reads them off mcp_config.
AUTH_MIRROR_FIELDS = ("requires_auth", "auth_type")

INTEGRATION_SPECS: tuple[CollectionSpec, ...] = (
    collection(
        "integrations",
        integration_repository,
        Rules(
            selects=FULL,
            normalisers=(
                drop_fields(*AUTH_MIRROR_FIELDS),
                refuse_public_without_slug,
            ),
            context=server_url_dedup_keys,
            references=(Reference(("created_by",), USERS, OnMissing.NULL),),
            # Derived now: the holders of the integration other than its creator.
            dropped=frozenset({"clone_count"}),
        ),
        Shape(children=integration_tools, child_tables=("integration_tools",)),
    ),
    CollectionSpec(
        collection="integrations",
        label="integrations.tools_stubs",
        selects=STUB,
        tables=("integration_tools",),
        normalisers=(current_spelling,),
        references=(Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),),
        move=_move_stub,
        expect=_expect_stub,
        read_back=_read_stubs,
        key_columns=("integration_id",),
        row_per_document=False,
    ),
    collection(
        "user_integrations",
        user_integration_repository,
        Rules(
            normalisers=(refuse_legacy_connected_account,),
            context=records_under_current_spelling,
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),
            ),
        ),
        Shape(children=integration_accounts, child_tables=("user_integration_accounts",)),
    ),
)
