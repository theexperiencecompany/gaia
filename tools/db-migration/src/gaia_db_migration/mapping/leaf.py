"""The leaf collections: one table each, rows straight from the repository's own mapping."""

from app.constants.briefing import GAIA_SOURCE, BriefItemSource
from app.db.repositories.browser_profiles import browser_profile_repository
from app.db.repositories.browser_tasks import browser_task_repository
from app.db.repositories.checkout_sessions import checkout_session_repository
from app.db.repositories.composio_toolkits import composio_toolkits_repository
from app.db.repositories.deploy_steps import deploy_steps_repository
from app.db.repositories.e2b_sandboxes import e2b_sandbox_repository
from app.db.repositories.email_verdicts import email_verdict_repository
from app.db.repositories.files import file_repository
from app.db.repositories.hil import hil_tool_risk_repository, tool_read_only_verdict_repository
from app.db.repositories.link_reports import link_report_repository
from app.db.repositories.llm_calls import llm_calls_repository
from app.db.repositories.openui_artifacts import openui_artifact_repository
from app.db.repositories.pending_brief_items import pending_brief_items_repository
from app.db.repositories.plans import plan_repository
from app.db.repositories.processed_webhooks import processed_webhook_repository
from app.db.repositories.provider_credentials import provider_credentials_repository
from app.db.repositories.search_urls import search_url_repository
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.support_requests import support_request_repository
from app.db.repositories.tool_shapes import tool_shapes_repository
from app.db.repositories.usage_snapshots import usage_snapshot_repository
from app.models.llm_call_models import carries_usage
from gaia_db_migration.build import Rules, collection
from gaia_db_migration.mapping.integrations import current_spelling
from gaia_db_migration.mapping.keys import (
    CONVERSATION_OWNERS,
    CONVERSATIONS,
    INTEGRATIONS,
    SHORT_LINKS,
    TODO_OWNERS,
    USERS,
    WORKFLOW_OWNERS,
    WORKFLOW_RUN_OWNERS,
)
from gaia_db_migration.normalise import default_fields, drop_fields, iso_dates, null_empty
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec, Dedupe, OnMissing, Quarantined, Reference

OWNED = Reference(("user_id",), USERS, OnMissing.DROP)
#: How Mongo spelled a tool shape's scope: one shared scope, or one per MCP integration.
GLOBAL_SHAPE_SCOPE = "global"
MCP_SHAPE_SCOPE_PREFIX = "mcp:"
OK = "ok"
ERROR = "error"
NO_USAGE = "no_usage"
OF_CONVERSATION = Reference(("conversation_id",), CONVERSATIONS, OnMissing.DROP)


def own_items_under_no_integration(document: RawDocument) -> RawDocument:
    """Store GAIA's own items (source "gaia") under no integration, any other under its current id."""
    if document["integration_id"] == GAIA_SOURCE:
        return {**document, "integration_id": None}
    return current_spelling(document)


def shape_scope_as_integration(document: RawDocument) -> RawDocument:
    """Key a shared tool's shape by no integration and an MCP tool's by its integration."""
    scope = str(document["scope"])
    keyed = {key: value for key, value in document.items() if key != "scope"}
    if scope == GLOBAL_SHAPE_SCOPE:
        return {**keyed, "integration_id": None}
    if not scope.startswith(MCP_SHAPE_SCOPE_PREFIX):
        raise Quarantined("scope: neither the global scope nor an MCP integration's")
    return {**keyed, "integration_id": scope.removeprefix(MCP_SHAPE_SCOPE_PREFIX)}


def file_type_from_content_type(document: RawDocument) -> RawDocument:
    """Move a legacy content_type to type (migrate_file_type_field, deleted)."""
    if "content_type" not in document:
        return document
    moved = {key: value for key, value in document.items() if key != "content_type"}
    if moved.get("type") is None:
        moved["type"] = document["content_type"]
    return moved


def features_without_titles(document: RawDocument) -> RawDocument:
    """Drop each feature's stored display title; the plan catalogue owns it, keyed by feature_key."""
    features = document.get("features")
    if not isinstance(features, list):
        return document
    return {
        **document,
        "features": [
            {key: value for key, value in feature.items() if key != "feature_title"}
            if isinstance(feature, dict)
            else feature
            for feature in features
        ],
    }


def llm_call_without_usage_failed(document: RawDocument) -> RawDocument:
    """Record an ok call that reported no tokens and no cost as failed no_usage, as the writer now does.

    The model refuses an ok row without usage (it would book a lost cost as free); rows stored
    before that rule keep their counts and become the no_usage failure they were.
    """
    if document.get("status", OK) != OK or carries_usage(
        document.get("input_tokens") or 0,
        document.get("output_tokens") or 0,
        document.get("cost_usd"),
    ):
        return document
    return {**document, "status": ERROR, "error_family": NO_USAGE}


def whole_millisecond_duration(document: RawDocument) -> RawDocument:
    """Round a call's wall time to the whole milliseconds the ledger keeps; Mongo stored float ms."""
    duration = document.get("duration_ms")
    if not isinstance(duration, float):
        return document
    return {**document, "duration_ms": round(duration)}


#: The run ids a call names; an ownerless call names none, as the ledger's writer now stores it.
LLM_CALL_RUN_IDS = ("conversation_id", "workflow_id", "workflow_execution_id")


def ownerless_call_names_no_run(document: RawDocument) -> RawDocument:
    """Clear the run ids of a call no user made: the shared tool classifier picked them up from context."""
    if document.get("user_id") is not None:
        return document
    return {**document, **dict.fromkeys(LLM_CALL_RUN_IDS)}


def held_source_by_kind(document: RawDocument) -> RawDocument:
    """Key a held brief item by the workflow or todo that held it, in the column its kind names."""
    kept = {key: value for key, value in document.items() if key != "source_id"}
    held_by = document.get("source_id")
    return {
        **kept,
        "workflow_id": held_by if document.get("source") == BriefItemSource.WORKFLOW else None,
        "todo_id": held_by if document.get("source") == BriefItemSource.TODO else None,
    }


def finished_step(document: RawDocument) -> RawDocument:
    """Name a release step by its _id; a step claimed but never finished has no row, so it runs again."""
    if document.get("applied_at") is None:
        raise Quarantined("applied_at: a release step claimed but never finished; it re-runs")
    return {**document, "name": str(document["_id"])}


LEAF_SPECS: tuple[CollectionSpec, ...] = (
    # Without its history a release re-runs every one-time step, and post_deploy refuses an
    # install with data that never ran the ChromaDB chunk move.
    collection(
        "deploy_steps",
        deploy_steps_repository,
        Rules(
            normalisers=(finished_step,),
            dropped=frozenset({"applied_at", "claimed_by", "claimed_at"}),
        ),
    ),
    collection(
        "subscription_plans",
        plan_repository,
        Rules(normalisers=(null_empty("dodo_product_id"),)),
    ),
    collection(
        "subscriptions",
        subscription_repository,
        Rules(
            normalisers=(
                iso_dates(
                    "created_at",
                    "updated_at",
                    "next_billing_date",
                    "previous_billing_date",
                    "cancelled_at",
                ),
                default_fields(cancel_at_next_billing_date=False),
            ),
            references=(OWNED,),
            dropped=frozenset({"metadata"}),
        ),
    ),
    collection("checkout_sessions", checkout_session_repository, Rules(references=(OWNED,))),
    collection("processed_webhooks", processed_webhook_repository),
    collection(
        "llm_calls",
        llm_calls_repository,
        Rules(
            normalisers=(
                llm_call_without_usage_failed,
                ownerless_call_names_no_run,
                whole_millisecond_duration,
            ),
            # Always false: backfill_key marks a rebuilt row now.
            dropped=frozenset({"backfilled"}),
            references=(
                OWNED,
                Reference(("conversation_id", "user_id"), CONVERSATION_OWNERS, OnMissing.NULL),
                Reference(("workflow_id", "user_id"), WORKFLOW_OWNERS, OnMissing.NULL),
                Reference(
                    ("workflow_execution_id", "user_id"), WORKFLOW_RUN_OWNERS, OnMissing.NULL
                ),
            ),
        ),
    ),
    collection(
        "usage_snapshots",
        usage_snapshot_repository,
        Rules(normalisers=(features_without_titles,), references=(OWNED,)),
    ),
    collection(
        "files",
        file_repository,
        Rules(
            normalisers=(
                drop_fields("embedding"),
                file_type_from_content_type,
                null_empty("description"),
            ),
            references=(OWNED, OF_CONVERSATION),
        ),
    ),
    collection("artifacts", openui_artifact_repository, Rules(references=(OWNED, OF_CONVERSATION))),
    collection(
        "support_requests",
        support_request_repository,
        Rules(
            normalisers=(drop_fields("priority", "tags", "resolved_at", "metadata"),),
            references=(OWNED,),
        ),
    ),
    collection(
        "search_urls",
        search_url_repository,
        Rules(
            normalisers=(null_empty("description"),), dedupe=Dedupe(keys=("url",), newest_by="_id")
        ),
    ),
    collection(
        "hil_tool_risk",
        hil_tool_risk_repository,
        Rules(dedupe=Dedupe(keys=("tool_name", "description_hash"), newest_by="classified_at")),
    ),
    collection("tool_read_only_verdicts", tool_read_only_verdict_repository),
    collection(
        "tool_output_shapes",
        tool_shapes_repository,
        Rules(
            normalisers=(shape_scope_as_integration,),
            references=(Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),),
        ),
    ),
    collection("email_verdicts", email_verdict_repository, Rules(references=(OWNED,))),
    collection(
        "signal_memory",
        signal_memory_repository,
        Rules(
            normalisers=(own_items_under_no_integration,),
            references=(OWNED, Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP)),
        ),
    ),
    collection("browser_profiles", browser_profile_repository, Rules(references=(OWNED,))),
    collection(
        "browser_tasks",
        browser_task_repository,
        # The deleted Browser-Use run path's failure reason; #2088 removed it from the record.
        Rules(
            references=(OWNED, OF_CONVERSATION),
            # actions: the same deleted path's action count, which nothing reads.
            dropped=frozenset({"failure", "actions"}),
            # A task no surface started stored "" before source was typed.
            normalisers=(null_empty("source"),),
        ),
    ),
    collection("e2b_sandboxes", e2b_sandbox_repository, Rules(references=(OWNED,))),
    collection(
        "pending_brief_items",
        pending_brief_items_repository,
        Rules(
            normalisers=(held_source_by_kind,),
            references=(
                OWNED,
                OF_CONVERSATION,
                Reference(("workflow_id", "user_id"), WORKFLOW_OWNERS, OnMissing.NULL),
                Reference(("todo_id", "user_id"), TODO_OWNERS, OnMissing.NULL),
            ),
        ),
    ),
    collection(
        "composio_toolkits",
        composio_toolkits_repository,
        Rules(references=(Reference(("created_by",), USERS, OnMissing.NULL),)),
    ),
    collection("provider_credentials", provider_credentials_repository),
    collection(
        "link_reports",
        link_report_repository,
        Rules(references=(Reference(("slug",), SHORT_LINKS, OnMissing.DROP),)),
    ),
)
