"""after-commit-effects: an after_commit callback may not reach a job, an email, billing or a workflow write."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import after_commit_effects
import pytest

_TREE = {
    "app/db/repositories/workflows.py": """
class WorkflowRepository:
    async def get(self, workflow_id):
        return await self._one(select(self._table))

    async def deactivate(self, workflow_id):
        await self._run(update(self._table).values(active=False))


workflow_repository = WorkflowRepository()
""",
    "app/workers/queue.py": """
async def enqueue_worker_job(pool, task, *args):
    await pool.enqueue_job(task, *args)
""",
    "app/services/email/service.py": """
async def send_email(message):
    await provider().send(message)
""",
    "app/services/payments/payment_service.py": """
from dodopayments import DodoPayments


class PaymentService:
    def __init__(self):
        self.client = DodoPayments()

    async def cancel(self, subscription_id):
        await asyncio.to_thread(self.client.subscriptions.update, subscription_id)

    def plan_label(self, plan):
        return plan.title()


payment_service = PaymentService()
""",
    "app/services/cache.py": """
async def refresh_plan_cache(user_id):
    await redis.delete(user_id)


def capture(user_id):
    posthog.capture(user_id)
""",
}

_HELPERS = """
from functools import partial

from app.db.repositories.workflows import workflow_repository
from app.services.cache import capture, refresh_plan_cache
from app.services.email.service import send_email
from app.services.payments.payment_service import payment_service
from app.workers.queue import enqueue_worker_job


async def queue_sync(user_id):
    await enqueue_worker_job(pool, "sync", user_id)


async def mail(user_id):
    await send_email(user_id)


async def lapse(user_id):
    await workflow_repository.deactivate(user_id)


async def look(user_id):
    await workflow_repository.get(user_id)


async def cancel(user_id):
    await payment_service.cancel(user_id)


def label(plan):
    return payment_service.plan_label(plan)


async def refresh(user_id):
    await refresh_plan_cache(user_id)
"""


def _flagged(tmp_path: Path, body: str) -> list[str]:
    for name, source in _TREE.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    service = tmp_path / "app/services/billing.py"
    service.write_text(
        _HELPERS + "async def operation(uow, user_id, pool, plan):\n" + body, encoding="utf-8"
    )
    return [v.detail for v in after_commit_effects.check([service])]


@pytest.mark.parametrize(
    ("body", "reached"),
    [
        pytest.param(
            "    uow.after_commit(partial(queue_sync, user_id))\n",
            "enqueue_worker_job() enqueues a job",
            id="a-partial-that-enqueues",
        ),
        pytest.param(
            "    uow.after_commit(lambda: pool.enqueue_job('x', user_id))\n",
            "enqueue_job() enqueues a job",
            id="a-lambda-that-enqueues",
        ),
        pytest.param(
            "    async def step():\n        await mail(user_id)\n\n    uow.after_commit(step)\n",
            "send_email() sends email",
            id="a-nested-def-that-mails",
        ),
        pytest.param(
            "    uow.after_commit(partial(lapse, user_id))\n",
            "workflow_repository.deactivate() writes workflow state",
            id="a-workflow-write",
        ),
        pytest.param(
            "    uow.after_commit(partial(cancel, user_id))\n",
            "the billing client",
            id="a-billing-call",
        ),
    ],
)
def test_a_step_that_must_not_be_lost_is_flagged(tmp_path: Path, body: str, reached: str) -> None:
    [detail] = _flagged(tmp_path, body)
    assert detail.endswith(reached)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("    uow.after_commit(partial(refresh, user_id))\n", id="a-cache-refresh"),
        pytest.param("    uow.after_commit(lambda: capture(user_id))\n", id="an-analytics-capture"),
        pytest.param("    uow.after_commit(partial(look, user_id))\n", id="a-workflow-read"),
        pytest.param(
            "    uow.after_commit(lambda: label(plan))\n",
            id="a-payment-service-method-that-never-calls-the-client",
        ),
        pytest.param(
            "    await queue_sync(user_id)\n    uow.after_commit(partial(refresh, user_id))\n",
            id="an-enqueue-outside-the-callback",
        ),
    ],
)
def test_a_droppable_step_passes(tmp_path: Path, body: str) -> None:
    assert _flagged(tmp_path, body) == []
