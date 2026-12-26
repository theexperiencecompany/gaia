"""Unified workflow queue service for background job management."""

from datetime import datetime
import hashlib
import json

from app.constants.log_tags import LogTag
from app.constants.waits import ANSWERED_CONTEXT_KEY
from app.constants.workflows import EXECUTE_WORKFLOW_TASK
from app.models.typed_answer import TypedAnswer
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log


class WorkflowQueueService:
    """Unified service for managing all workflow job queues."""

    @staticmethod
    async def queue_workflow_generation(workflow_id: str, user_id: str) -> bool:
        """Queue workflow generation as a background task."""
        try:
            pool = await RedisPoolManager.get_pool()

            job = await enqueue_worker_job(pool, "generate_workflow_steps", workflow_id, user_id)

            if job:
                log.set(workflow={"id": workflow_id, "status": "generation_queued"})
                log.info(
                    f"{LogTag.WORKFLOW} Queued workflow generation for with job ID",
                    workflow_id=workflow_id,
                    job_id=job.job_id,
                )
                return True
            log.error(
                f"{LogTag.WORKFLOW} Failed to queue workflow generation for",
                workflow_id=workflow_id,
                user_id=user_id,
            )
            return False

        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error queuing workflow generation for",
                workflow_id=workflow_id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return False

    @staticmethod
    async def queue_workflow_execution(
        workflow_id: str,
        user_id: str,
        context: dict[str, object] | None = None,
        *,
        defer_until: datetime | None = None,
        answered: TypedAnswer | None = None,
    ) -> bool:
        """Queue workflow execution as a background task, now or at defer_until.

        Uses a deterministic _job_id hashed from workflow + user + context so
        a duplicate enqueue collapses to one run while queued/executing (ARQ
        rejects a same-id job). keep_result=0 frees the id once the run
        finishes, so a later legitimate re-run is never blocked.
        """
        # What they typed may let the run act unasked: it comes in as answered, never in a caller's bag.
        carried = {k: v for k, v in (context or {}).items() if k != ANSWERED_CONTEXT_KEY}
        if answered is not None:
            carried[ANSWERED_CONTEXT_KEY] = answered.model_dump()
        try:
            pool = await RedisPoolManager.get_pool()

            dedup_payload = json.dumps(
                {"workflow_id": workflow_id, "user_id": user_id, "context": carried},
                sort_keys=True,
                default=str,
            )
            job_id = (
                f"{EXECUTE_WORKFLOW_TASK}:"
                + hashlib.sha256(dedup_payload.encode()).hexdigest()[:32]
            )

            job = await enqueue_worker_job(
                pool,
                EXECUTE_WORKFLOW_TASK,
                workflow_id,
                carried,
                _job_id=job_id,
                _defer_until=defer_until,
            )

            if job is None:
                # A job with this id is already queued or running — the duplicate
                # enqueue was deduped. That's the intended outcome, not a failure.
                log.info(
                    f"{LogTag.WORKFLOW} Workflow execution already queued; deduped duplicate enqueue",
                    workflow_id=workflow_id,
                    job_id=job_id,
                )
                return True

            log.set(
                workflow={"id": workflow_id, "status": "execution_queued"},
                arq_job_id=job.job_id,
                queue_mode="deferred" if defer_until else "immediate",
                defer_until=defer_until.isoformat() if defer_until else None,
            )
            log.info(
                f"{LogTag.WORKFLOW} Queued workflow execution for with job ID",
                workflow_id=workflow_id,
                job_id=job.job_id,
            )
            return True

        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error queuing workflow execution for",
                workflow_id=workflow_id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return False

    @staticmethod
    async def queue_todo_workflow_generation(
        todo_id: str, user_id: str, title: str, description: str = ""
    ) -> bool:
        """Queue todo workflow generation as a background task.

        This triggers process_workflow_generation_task which:
        1. Creates workflow with is_todo_workflow=True
        2. Links it to the todo
        3. Broadcasts WebSocket event when complete
        """
        try:
            pool = await RedisPoolManager.get_pool()

            job = await enqueue_worker_job(
                pool,
                "process_workflow_generation_task",
                todo_id,
                user_id,
                title,
                description,
            )

            if job:
                # Set a Redis flag to indicate workflow generation is pending
                # This allows status endpoint to return is_generating=true
                # Note: ArqRedis pool IS the redis connection
                await pool.set(
                    f"todo_workflow_generating:{todo_id}",
                    "1",
                    ex=300,  # 5 minute TTL
                )

                log.info(
                    f"{LogTag.WORKFLOW} Queued todo workflow generation for with job ID",
                    todo_id=todo_id,
                    job_id=job.job_id,
                )
                return True
            log.error(
                f"{LogTag.WORKFLOW} Failed to queue todo workflow generation for",
                todo_id=todo_id,
                user_id=user_id,
            )
            return False

        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error queuing todo workflow generation for",
                todo_id=todo_id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return False

    @staticmethod
    async def is_workflow_generating(todo_id: str) -> bool:
        """Check if workflow generation is in progress for a todo."""
        try:
            pool = await RedisPoolManager.get_pool()
            result = await pool.get(f"todo_workflow_generating:{todo_id}")
            return result is not None
        except Exception as exc:
            # False means "nothing in flight", so a Redis outage here lets a second
            # generation start for the same todo. Cheap to recover from, but not
            # something to discover without a log line.
            log.warning(
                f"{LogTag.WORKFLOW} Could not read workflow-generating flag",
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return False

    @staticmethod
    async def clear_workflow_generating_flag(todo_id: str) -> None:
        """Clear the workflow generating flag after completion."""
        try:
            pool = await RedisPoolManager.get_pool()
            await pool.delete(f"todo_workflow_generating:{todo_id}")
        except Exception as e:
            log.warning(
                f"{LogTag.WORKFLOW} Failed to clear generating flag for",
                todo_id=todo_id,
                error=str(e),
                error_type=type(e).__name__,
            )
