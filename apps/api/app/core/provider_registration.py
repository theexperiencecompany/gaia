"""Unified startup/shutdown for the API process and the background jobs it runs.

Registers lazy providers (fast, every process start), then initializes
services: blocking during startup when hot reloading is enabled, or
scheduled in the background otherwise so the server can start serving quickly.

Background warmup failures are logged, not fatal. LazyLoader's per-provider
locks let a request handler safely call providers.aget(...) concurrently with
warmup instead of double-initializing. Use providers.aget(...) for async
providers; providers.get(...) is sync-only.
"""

import asyncio
from collections.abc import Callable
import gc
import signal
import warnings

from pydantic import PydanticDeprecatedSince20

from app.agents.core.graph_builder.build_graph import build_graphs
from app.agents.core.graph_builder.checkpointer_manager import init_checkpointer_manager
from app.agents.llm.client import register_llm_providers
from app.agents.llm.model_catalog import init_openrouter_model_catalog
from app.agents.tools.core.registry import init_tool_registry
from app.agents.tools.core.store import init_embeddings
from app.config.langfuse import init_langfuse
from app.config.posthog import init_posthog
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.startup import (
    AUTO_PROVIDER_CONCURRENCY,
    PROD_PROVIDER_WARMUP_CONCURRENCY,
)
from app.core.lazy_loader import providers
from app.db.postgresql import init_postgresql_engine
from app.db.rabbitmq import declare_outbound_topology_on_startup, init_rabbitmq_publisher
from app.db.redis import redis_cache
from app.db.vector.catalog_provider import initialize_catalog_store
from app.helpers.lifespan_helpers import (
    StartupService,
    _process_results,
    close_checkpointer_manager,
    close_langfuse,
    close_mcp_client_pool,
    close_postgresql_async,
    close_publisher_async,
    close_reminder_scheduler,
    close_websocket_async,
    close_workflow_scheduler,
    init_reminder_service,
    init_websocket_broadcast_listener,
    init_workflow_service,
)
from app.services.blob_store import ensure_blob_store_ready
from app.services.cloudinary_config import init_cloudinary
from app.services.composio.composio_service import init_composio_service
from app.services.composio.custom_tools.fetched_mail_buckets import install_fetched_mail_bucketer
from app.services.delivery_alerts.slack import init_delivery_alerts_slack
from app.services.integrations.catalogue import load_integration_catalogue
from app.services.mcp.credential_vault import check_key_ring
from app.services.mcp.mcp_client_pool import init_mcp_client_pool
from app.services.sandbox.lifecycle import warm_local_sandbox_image
from app.services.sandbox.pool import init_sandbox_pool
from app.services.startup_validation import validate_startup_requirements
from app.services.storage.bootstrap import init_juicefs_mount
from app.services.todos.desk_mail_buckets import desk_bucketed_views
from app.services.tools.tools_warmup import warmup_tools_cache
from app.services.workspace_sync import init_system_subtree, resync_stale_user_workspaces
from app.utils.concurrency import capture_running_loop
from shared.py.wide_events import log, spawn_logged_task


def setup_warnings() -> None:
    """Set up common warning filters."""
    warnings.filterwarnings(
        "ignore", category=PydanticDeprecatedSince20, module="langchain_core.tools.base"
    )


setup_warnings()


# Warmup tasks are tracked so shutdown can cancel them. `spawn_logged_task`
# already keeps its own strong reference for GC safety and gives each task a
# wide-event boundary; this list exists purely for the cancel-on-shutdown pass.
_background_tasks: list[asyncio.Task[None]] = []


def _freeze_startup_objects() -> None:
    """Take everything startup built out of garbage collection; it lives as long as the process.

    A full collection walks every object on the event loop: over a million of them stalled
    every reply for half a second, a few times an hour.
    """
    gc.collect()
    gc.freeze()


def _initialize_in_background(
    services: list[StartupService], services_ready: asyncio.Event
) -> None:
    """Initialize services in one background task, set services_ready, then warm every provider.

    A required service that fails stops the process (SIGTERM) so the orchestrator restarts it:
    background jobs never start, and the API never keeps serving, on a half-initialized process.
    """

    async def _run_all() -> None:
        results = await asyncio.gather(
            *(service.func() for service in services), return_exceptions=True
        )
        try:
            _process_results(results, services)
        except RuntimeError:
            log.error(
                f"{LogTag.STARTUP} Background init failed a required service; stopping the process"
            )
            signal.raise_signal(signal.SIGTERM)
            return
        log.info(f"{LogTag.STARTUP} Background init completed", services_count=len(services))
        services_ready.set()
        await providers.warmup_all(concurrency=PROD_PROVIDER_WARMUP_CONCURRENCY, strict=False)
        _freeze_startup_objects()
        log.info(f"{LogTag.STARTUP} Background provider warmup finished")

    _background_tasks.append(spawn_logged_task("startup_warmup", _run_all()))


def register_lazy_providers() -> None:
    """Register all lazy providers (dormant until first access).

    Fast, no I/O — safe on every process start. Split out from unified_startup
    so a test harness can populate the registry without full eager-service
    startup. Many providers are async def, but @lazy_provider wraps them in a
    sync registration function, so these calls aren't awaited.
    """
    log.info(f"{LogTag.STARTUP} Registering lazy providers...")

    registrations: tuple[Callable[[], object], ...] = (
        init_postgresql_engine,
        init_rabbitmq_publisher,
        register_llm_providers,
        init_openrouter_model_catalog,
        build_graphs,
        init_checkpointer_manager,
        init_tool_registry,
        init_composio_service,
        init_mcp_client_pool,
        init_embeddings,
        initialize_catalog_store,
        init_cloudinary,
        validate_startup_requirements,
        init_juicefs_mount,
        init_sandbox_pool,
        init_posthog,
        init_langfuse,
        init_delivery_alerts_slack,
    )

    for register in registrations:
        register()
    log.info(f"{LogTag.STARTUP} All lazy providers registered successfully")


def boot_process() -> None:
    """Capture the running loop, install the desk mail bucketer, register the lazy providers: any process's boot.

    The loop is captured first, on the loop the async clients are built on, so a
    worker thread (a sync Composio custom tool) dispatches back onto it instead of
    stranding a Redis client on a fresh loop.
    """
    capture_running_loop()
    install_fetched_mail_bucketer(desk_bucketed_views)
    register_lazy_providers()


async def unified_startup() -> asyncio.Event:
    """Register lazy providers and initialize services; the event returned is set once the required ones are up.

    Raises RuntimeError if a required service fails during a blocking startup.
    """
    services_ready = asyncio.Event()
    log.info(f"{LogTag.STARTUP} Starting with unified provider system...")

    boot_process()
    check_key_ring()

    # Before anything serves: a blob volume or bucket that cannot take writes stops the boot.
    await ensure_blob_store_ready()

    # In development and in the ARQ worker these initialize during startup;
    # in production FastAPI they're scheduled to initialize in the background.
    eager_services = [
        StartupService(redis_cache.verify_connection, "redis", required=True),
        StartupService(init_reminder_service, "reminder_service", required=True),
        StartupService(init_workflow_service, "workflow_service", required=True),
        StartupService(load_integration_catalogue, "integration_catalogue", required=True),
        # JuiceFS mount — best-effort: the provider is a no-op when R2/JFS settings
        # are unconfigured, and a storage-backend fault (R2 read errors) must degrade
        # file features, not crash the worker.
        StartupService(lambda: providers.aget("juicefs_mount"), "juicefs_mount", required=False),
        # Shared system subtree (INDEX/GUIDE/builtin skills) — best-effort optimization;
        # falls back to per-user copies. Awaits the mount internally.
        StartupService(init_system_subtree, "system_subtree", required=False),
    ]

    # Outbound bot-message queues must exist before any executor reply or
    # reminder is published.
    eager_services.append(
        StartupService(declare_outbound_topology_on_startup, "outbound_topology", required=True)
    )

    eager_services.append(
        StartupService(
            init_websocket_broadcast_listener, "websocket_broadcast_listener", required=True
        )
    )
    # Re-sync active users whose skill catalog is stale (deploy shipped new
    # skills). Detached so it never blocks boot.
    if settings.background_work_enabled:
        _background_tasks.append(
            spawn_logged_task("workspace_stale_resync", resync_stale_user_workspaces())
        )

    startup_services: list[StartupService] = list(eager_services)
    startup_services.append(
        StartupService(
            # strict=True + required=True let an ERROR-strategy provider (e.g.
            # tool_registry) abort a blocking boot instead of coming up broken;
            # warmup_all below stays lenient since the server is already serving.
            lambda: providers.initialize_auto_providers(
                concurrency=AUTO_PROVIDER_CONCURRENCY,
                strict=True,
            ),
            "lazy_providers_auto_initializer",
            required=True,
        )
    )
    # Detached: with a local model, embedding every connected app's tools takes minutes.
    _background_tasks.append(spawn_logged_task("tools_cache_warmup", warmup_tools_cache()))
    # Detached: the first code a self-hoster ran waited 20 s or more for this build.
    if settings.deployment.local_code_sandbox:
        _background_tasks.append(
            spawn_logged_task("local_sandbox_image", warm_local_sandbox_image())
        )

    # Hot reloading disabled: start serving quickly, initialize in the background.
    if not settings.ENABLE_LAZY_LOADING:
        log.info(f"{LogTag.STARTUP} Initializing services in the background (non-blocking startup)")
        _initialize_in_background(startup_services, services_ready)
        return services_ready

    # Build parallel execution tasks (faster startup via concurrency)
    startup_tasks = [service.func() for service in startup_services]

    try:
        # Execute all tasks in parallel (return_exceptions prevents cascade failures)
        results = await asyncio.gather(*startup_tasks, return_exceptions=True)
        _process_results(
            results, startup_services
        )  # raise on required failures; degrade best-effort

        log.info(f"{LogTag.STARTUP} All services initialized successfully")
        log.info(f"{LogTag.STARTUP} Startup complete")

    except Exception as e:
        log.error(
            f"{LogTag.STARTUP} Error during startup",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise RuntimeError("startup failed") from e
    _freeze_startup_objects()
    services_ready.set()
    return services_ready


async def unified_shutdown() -> None:
    """Close every service in parallel; one failure doesn't stop the others."""
    log.info(f"{LogTag.STARTUP} Shutting down ...")

    # Cancel any background warmup tasks first.
    if _background_tasks:
        log.info(
            f"{LogTag.STARTUP} Cancelling background tasks",
            _background_tasks_count=len(_background_tasks),
        )
        for task in _background_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*_background_tasks, return_exceptions=True)
        _background_tasks.clear()

    shutdown_services = [
        (close_postgresql_async, "postgresql"),
        (close_reminder_scheduler, "reminder_scheduler"),
        (close_workflow_scheduler, "workflow_scheduler"),
        (close_checkpointer_manager, "checkpointer_manager"),
        (close_mcp_client_pool, "mcp_client_pool"),
        (close_langfuse, "langfuse"),
        (close_publisher_async, "publisher"),
        (close_websocket_async, "websocket"),
    ]

    # Build parallel cleanup tasks (faster shutdown via concurrency)
    shutdown_tasks = [shutdown_func() for shutdown_func, _ in shutdown_services]
    shutdown_service_names = [service_name for _, service_name in shutdown_services]

    try:
        # Execute cleanup in parallel with isolated error handling
        # return_exceptions=True ensures one failure doesn't block other cleanups
        shutdown_results = await asyncio.gather(*shutdown_tasks, return_exceptions=True)

        # Log failures without stopping other cleanup operations
        for i, result in enumerate(shutdown_results):
            if isinstance(result, Exception):
                log.error(
                    f"{LogTag.STARTUP} Error during service shutdown",
                    service_name=shutdown_service_names[i],
                    error_type=type(result).__name__,
                )

        log.info(f"{LogTag.STARTUP} services shutdown completed")

    except Exception as e:
        log.error(
            f"{LogTag.STARTUP} Error during shutdown",
            error=str(e),
            error_type=type(e).__name__,
        )

    log.info(f"{LogTag.STARTUP} shutdown complete")
