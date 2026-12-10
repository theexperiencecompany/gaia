"""Enqueue side of a support request's emails.

The jobs live in app/workers/tasks/support_email_tasks.py; this is the one place their names
and job ids are derived. It sits on the service side for the same reason signup_delivery does:
importing app.workers.tasks from a service closes an import cycle.
"""

from app.constants.email import (
    SUPPORT_TEAM_EMAIL_JOB_ID_TEMPLATE,
    SUPPORT_TEAM_EMAIL_TASK,
    SUPPORT_USER_EMAIL_JOB_ID_TEMPLATE,
    SUPPORT_USER_EMAIL_TASK,
)
from app.models.outbox_models import SupportEmails
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def enqueue_support_emails(request: SupportEmails) -> None:
    """Queue one job per email of a stored request: each support address, then the user's confirmation.

    Only the request id is queued; the job reads the stored row, attachments included. The job
    ids are the ticket's, so the outbox running this twice queues each email once.
    """
    pool = await RedisPoolManager.get_pool()
    for support_email in request.support_emails:
        await enqueue_worker_job(
            pool,
            SUPPORT_TEAM_EMAIL_TASK,
            request.request_id,
            support_email,
            _job_id=SUPPORT_TEAM_EMAIL_JOB_ID_TEMPLATE.format(
                ticket_id=request.ticket_id, support_email=support_email
            ),
        )
    await enqueue_worker_job(
        pool,
        SUPPORT_USER_EMAIL_TASK,
        request.request_id,
        _job_id=SUPPORT_USER_EMAIL_JOB_ID_TEMPLATE.format(ticket_id=request.ticket_id),
    )
