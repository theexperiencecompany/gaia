import asyncio
from collections.abc import Awaitable, Callable
from typing import NamedTuple

from langfuse import get_client

from app.config.langfuse import LANGFUSE_PROVIDER_NAME
from app.config.settings import settings
from app.core.lazy_loader import providers
from app.core.websocket_broadcast_listener import (
    start_websocket_broadcast_listener,
    stop_websocket_broadcast_listener,
)
from app.db.postgresql import close_postgresql_db
from app.db.rabbitmq import get_rabbitmq_publisher
from app.services.reminder_service import reminder_scheduler
from app.services.workflow.scheduler import workflow_scheduler
from shared.py.wide_events import log


async def init_reminder_service() -> None:
    """Initialize reminder scheduler and scan for pending reminders."""
    try:
        await reminder_scheduler.initialize()
        if settings.background_work_enabled:
            await reminder_scheduler.scan_and_schedule_pending_tasks()
        log.info("Reminder scheduler initialized")
    except Exception as e:
        log.error(
            "Failed to initialize reminder scheduler", error=str(e), error_type=type(e).__name__
        )
        raise


async def init_workflow_service() -> None:
    """Initialize workflow service."""
    try:
        await workflow_scheduler.initialize()
        if settings.background_work_enabled:
            await workflow_scheduler.scan_and_schedule_pending_tasks()
        log.info("Workflow service initialized")
    except Exception as e:
        log.error(
            "Failed to initialize workflow service", error=str(e), error_type=type(e).__name__
        )
        raise


async def init_websocket_broadcast_listener() -> None:
    """Subscribe this replica to the WebSocket broadcast fan-out."""
    try:
        start_websocket_broadcast_listener()
    except Exception as e:
        log.error(
            "Failed to start WebSocket broadcast listener",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def init_mongodb_async() -> None:
    """Initialize MongoDB and create database indexes."""
    try:
        # Deferred import: deferred import kept out of module load path
        from app.db.mongodb.mongodb import init_mongodb  # noqa: PLC0415 -- deferred

        mongo_client = init_mongodb()
        await mongo_client._initialize_indexes()
        log.info("MongoDB initialized and indexes created")
    except Exception as e:
        log.error(
            "Failed to initialize MongoDB and create indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


# Shutdown methods
async def close_postgresql_async() -> None:
    """Close PostgreSQL database connection."""
    try:
        await close_postgresql_db()
        log.info("PostgreSQL database closed")
    except Exception as e:
        log.error("Error closing PostgreSQL database", error=str(e), error_type=type(e).__name__)


async def close_reminder_scheduler() -> None:
    try:
        from app.services.reminder_service import reminder_scheduler  # noqa: PLC0415 -- function

        await reminder_scheduler.close()
        log.info("Reminder scheduler closed")
    except Exception as e:
        log.error("Error closing reminder scheduler", error=str(e), error_type=type(e).__name__)


async def close_workflow_scheduler() -> None:
    try:
        await workflow_scheduler.close()
        log.info("Workflow scheduler closed")
    except Exception as e:
        log.error("Error closing workflow scheduler", error=str(e), error_type=type(e).__name__)


async def close_websocket_async() -> None:
    """Unsubscribe this replica from the WebSocket broadcast fan-out."""
    try:
        await stop_websocket_broadcast_listener()
    except Exception as e:
        log.error(
            "Error stopping WebSocket broadcast listener",
            error=str(e),
            error_type=type(e).__name__,
        )


async def close_publisher_async() -> None:
    """Close publisher connection."""
    try:
        # Avoid initializing the publisher during shutdown.
        if not providers.is_initialized("rabbitmq_publisher"):
            return

        publisher = await get_rabbitmq_publisher()

        if publisher:
            await publisher.close()

        log.info("Publisher closed")
    except Exception as e:
        log.error("Error closing publisher", error=str(e), error_type=type(e).__name__)


async def close_checkpointer_manager() -> None:
    """Close checkpointer manager and connection pool."""
    try:
        # Avoid initializing the checkpointer during shutdown.
        if not providers.is_initialized("checkpointer_manager"):
            return

        checkpointer_manager = await providers.aget("checkpointer_manager")
        if checkpointer_manager:
            await checkpointer_manager.close()
            log.info("Checkpointer manager closed")
    except Exception as e:
        log.error("Error closing checkpointer manager", error=str(e), error_type=type(e).__name__)


async def close_mcp_client_pool() -> None:
    """Close MCP client pool and all active connections."""
    try:
        if providers.is_initialized("mcp_client_pool"):
            pool = await providers.aget("mcp_client_pool")
            if pool:
                await pool.shutdown()
                log.info("MCP client pool closed")
    except Exception as e:
        log.error("Error closing MCP client pool", error=str(e), error_type=type(e).__name__)


async def close_langfuse() -> None:
    """Flush pending trace spans and stop Langfuse's exporter threads."""
    try:
        # Avoid building a client during shutdown.
        if providers.is_initialized(LANGFUSE_PROVIDER_NAME):
            # shutdown() blocks on the export; the loop must stay free for the other closers.
            await asyncio.to_thread(get_client(public_key=settings.LANGFUSE_PUBLIC_KEY).shutdown)
            log.info("Langfuse flushed and closed")
    except Exception as e:
        log.error("Error closing Langfuse", error=str(e), error_type=type(e).__name__)


class StartupService(NamedTuple):
    """A startup coroutine plus whether its failure is fatal.

    required=True  → failure aborts startup (Mongo, Redis, schedulers, outbound
    topology): the process is useless without it, so crashing is the honest signal.
    required=False → best-effort: optional infrastructure / optimizations the app
    degrades gracefully without (the JuiceFS mount, the shared system subtree, cache
    warmups). A storage-backend fault hitting one of these used to take down the whole
    ARQ worker; now it logs and the process keeps running. Criticality lives on the
    descriptor at its definition site so it can't drift from a separate lookup table.
    """

    func: Callable[[], Awaitable[object]]
    name: str
    required: bool = True


def _process_results(results: list[object], services: list[StartupService]) -> None:
    """Raise if any REQUIRED startup service failed; degrade (log) for best-effort ones.

    A best-effort service failing for ANY reason (not just I/O) is non-fatal. Required
    services still hard-fail so a genuine misconfiguration surfaces loudly instead of a
    half-initialized process.
    """
    required_failures = []
    for result, service in zip(results, services):
        if not isinstance(result, Exception):
            continue
        if service.required:
            required_failures.append(service.name)
            log.error("Failed to initialize", name=service.name, result=result)
        else:
            log.warning(
                "Best-effort startup service failed; continuing degraded",
                name=service.name,
                result=result,
            )

    if required_failures:
        error_msg = f"Failed to initialize required services: {required_failures}"
        log.error(error_msg)
        raise RuntimeError(error_msg)
