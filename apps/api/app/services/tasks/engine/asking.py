"""What a finished task still asks of the user: nothing."""

from app.constants.waits import WaiterKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, TaskAsksWithdrawal
from app.models.task_models import TaskDocument
from app.services.question_service import take_question_of


@unit_of_work
async def stop_asking(task: TaskDocument, finish_key: str) -> None:
    """Close what a finished or taken back task still waited for, and owe its approval cards being taken back.

    A yes to a card of such a task would do nothing, and the user would think it had.
    """
    await take_question_of(task.user_id, WaiterKind.TASK, task.id, "task_over")
    await wait_repository.drop_connections_of(task.user_id, task.id)
    await outbox_repository.add(
        [
            Owed(
                payload=TaskAsksWithdrawal(user_id=task.user_id, task_id=task.id),
                key=f"{task.id}:{finish_key}",
            )
        ],
        user_id=task.user_id,
    )
