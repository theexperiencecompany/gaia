"""What one fire did, read where it is authoritative.

The execution record, the workflow and the playbook come from their repositories; the
playbook lifecycle's own account of the fire (mode, reason, for_each counts, a discard)
comes from the worker's wide events, which the worker writes as JSON lines. A
scenario asserts on this Observation and nothing else: never on prose.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Iterator
from datetime import datetime
import json
from pathlib import Path
import re
import time
from typing import Any, TypeVar, cast

from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.database import Database
import redis

from app.config.settings import settings
from app.constants.cache import EXECUTOR_BUSY_PREFIX, RATE_LIMIT_KEY_PREFIX
from app.db.mongodb.mongodb import MONGO_DATABASE_NAME
from app.db.postgresql import close_postgresql_db, init_postgresql_engine
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import workflow_repository
from app.models.playbook_models import ForEachStep
from app.models.workflow_execution_models import RecordedCall
from app.models.workflow_models import WorkflowUpdate

from .client import EXECUTION_WAIT_SECONDS, SETTLE_SECONDS, Execution, GaiaClient

_T = TypeVar("_T")

FINISHED = frozenset({"success", "failed", "skipped"})
PLAYBOOK_DECISION_TOOLS = frozenset({"write_playbook", "decline_playbook", "disable_playbook"})
ERROR_CODE = re.compile(r'"error":\s*"(\w+)"')
#: How long to wait for the previous fire's executor to let go of the conversation.
LOCK_WAIT_SECONDS = 180


class PlaybookState(BaseModel):
    playbook_id: str
    revision: int
    last_run_status: str
    suspect_streak: int
    heal_attempts: int
    tools: list[str]
    has_for_each: bool


class WorkflowState(BaseModel):
    activated: bool
    deactivated_reason: str | None
    blocked_on_integrations: list[str]
    last_discard_reason: str | None


class ForEachCount(BaseModel):
    step: str
    items: int
    ran: int


class Observation(BaseModel):
    """One fire, after it settled."""

    execution: Execution
    playbook: PlaybookState | None
    workflow: WorkflowState
    modes: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    discards: list[str] = Field(default_factory=list)
    for_each: list[ForEachCount] = Field(default_factory=list)
    #: Each playbook decision this fire made, as "<tool>:<ok | error code>".
    decisions: list[str] = Field(default_factory=list)
    #: What each refused write_playbook told the model, from the fire's trace.
    refusals: list[str] = Field(default_factory=list)


class WorkerLog:
    """The worker's JSON log, read from where the fire started."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def position(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0

    def events_since(self, position: int, workflow_id: str) -> Iterator[dict[str, Any]]:
        with self.path.open() as handle:
            handle.seek(position)
            for line in handle:
                if not line.startswith("{"):
                    continue
                try:
                    event: dict[str, Any] = json.loads(line)
                except ValueError:
                    continue
                if event.get("workflow_id") == workflow_id:
                    yield event


class Store:
    """Direct reads of the rows a fire writes, for one user; the drive changes state through the API.

    Workflows, playbooks, runs and todos are read through their repositories on one event loop
    the store owns, so the Postgres engine stays on the loop it connected from. Notifications
    are still read from Mongo.
    """

    def __init__(self, user_id: str) -> None:
        client: MongoClient[dict[str, Any]] = MongoClient(settings.MONGO_DB)
        self.db: Database[dict[str, Any]] = client[MONGO_DATABASE_NAME]
        self.redis = redis.Redis.from_url(settings.REDIS_URL)
        self.user_id = user_id
        self._loop = asyncio.new_event_loop()
        init_postgresql_engine()

    def _run(self, work: Coroutine[Any, Any, _T]) -> _T:
        return self._loop.run_until_complete(work)

    def close(self) -> None:
        """Close the Postgres engine and the store's loop."""
        self._run(close_postgresql_db())
        self._loop.close()

    def wait_for_executor_lock(self, workflow_id: str, limit: int = LOCK_WAIT_SECONDS) -> None:
        """Wait until no executor holds the workflow's conversation.

        A fire that arrives while the previous fire's executor is still
        finishing is recorded as skipped or queued, by design; the drive fires
        as a scheduler would, one run at a time, so it waits for the lock.
        """
        latest, _ = self._run(
            workflow_executions_repository.list_for_workflow(
                workflow_id, self.user_id, limit=1, offset=0
            )
        )
        conversation_id = latest[0].conversation_id if latest else None
        if not conversation_id:
            return
        key = f"{EXECUTOR_BUSY_PREFIX}{conversation_id}"
        deadline = time.monotonic() + limit
        while self.redis.exists(key):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"executor lock {key} still held after {limit}s; a fire now would be "
                    "recorded as skipped, not as a scenario result"
                )
            time.sleep(3)

    def reset_rate_limits(self, user_id: str) -> int:
        """Clear the dev user's tiered rate-limit counters.

        Sixty fires in a quarter of an hour is a drive, not a user, and the
        limiter is right to refuse it; the drive is about the playbook surface,
        so the counters are cleared before each fire rather than the limit
        raised for everyone. Dev tool, dev user: never point this at production.
        """
        keys = list(self.redis.scan_iter(match=f"{RATE_LIMIT_KEY_PREFIX}:{user_id}:*"))
        return cast(int, self.redis.delete(*keys)) if keys else 0

    def playbook(self, workflow_id: str) -> PlaybookState | None:
        stored = self._run(playbook_repository.get_for_workflow(workflow_id, self.user_id))
        if stored is None:
            return None
        return PlaybookState(
            playbook_id=stored.playbook_id,
            revision=stored.revision,
            last_run_status=stored.last_run_status.value,
            suspect_streak=stored.suspect_streak,
            heal_attempts=stored.heal_attempts,
            tools=[step.tool for step in stored.steps],
            has_for_each=any(isinstance(step, ForEachStep) for step in stored.steps),
        )

    def workflow(self, workflow_id: str) -> WorkflowState:
        stored = self._run(workflow_repository.get_for_user(workflow_id, self.user_id))
        if stored is None:
            raise RuntimeError(f"workflow {workflow_id} vanished")
        discard = stored.last_playbook_discard
        return WorkflowState(
            activated=stored.activated,
            deactivated_reason=stored.deactivated_reason,
            blocked_on_integrations=stored.blocked_on_integrations,
            last_discard_reason=discard.reason if discard else None,
        )

    def _trace(self, execution_id: str) -> list[RecordedCall]:
        stored = self._run(workflow_executions_repository.get_for_user(execution_id, self.user_id))
        return stored.trace if stored else []

    def decisions(self, execution_id: str) -> list[str]:
        """Each playbook decision in the fire's trace, as "<tool>:<ok | error code>"."""
        found: list[str] = []
        for call in self._trace(execution_id):
            if call.tool_name in PLAYBOOK_DECISION_TOOLS:
                error = ERROR_CODE.search(call.result_digest)
                found.append(f"{call.tool_name}:{error.group(1) if error else 'ok'}")
        return found

    def refusals(self, execution_id: str) -> list[str]:
        """What each refused write_playbook in the fire's trace answered.

        Read from the trace, written with the execution, rather than the worker's
        log: the executor's wide event can land seconds after the fire settles.
        """
        return [
            call.result_digest
            for call in self._trace(execution_id)
            if call.tool_name == "write_playbook" and ERROR_CODE.search(call.result_digest)
        ]

    def executions(self, workflow_id: str) -> list[Execution]:
        stored, _ = self._run(
            workflow_executions_repository.list_for_workflow(
                workflow_id, self.user_id, limit=0, offset=0
            )
        )
        return [Execution.model_validate(execution.model_dump()) for execution in stored]

    def count_todos(self, user_id: str, title_regex: str) -> int:
        pattern = re.compile(title_regex)
        todos = self._run(todo_repository.list_for_user(user_id))
        return sum(1 for todo in todos if pattern.search(todo.title))

    def tool_names(self, execution_id: str) -> list[str]:
        """The tools the fire called, in order, from its recorded trace."""
        return [call.tool_name for call in self._trace(execution_id)]

    def count_notifications(self, user_id: str, since: datetime, title_regex: str) -> int:
        return self.db["notifications"].count_documents(
            {
                "user_id": user_id,
                "created_at": {"$gte": since},
                "original_request.content.title": {"$regex": title_regex},
            }
        )

    def edit_workflow_prompt(self, workflow_id: str, prompt: str) -> None:
        """Edit the prompt behind the API's back, so the stale-hash discard is exercised without regenerating the steps."""
        self._run(
            workflow_repository.update_for_user(
                workflow_id, self.user_id, WorkflowUpdate(prompt=prompt)
            )
        )


def fire_and_observe(
    client: GaiaClient, store: Store, log: WorkerLog, workflow_id: str, *, user_id: str
) -> Observation:
    """Execute once, wait for the record to finish, let bookkeeping land, read everything."""
    before = len(store.executions(workflow_id))
    store.wait_for_executor_lock(workflow_id)
    position = log.position()
    store.reset_rate_limits(user_id)
    client.execute(workflow_id)
    deadline = time.monotonic() + EXECUTION_WAIT_SECONDS
    while time.monotonic() < deadline:
        executions = store.executions(workflow_id)
        if len(executions) > before and executions[0].status in FINISHED:
            time.sleep(SETTLE_SECONDS)
            return _observe(store, log, workflow_id, position, executions[0])
        time.sleep(5)
    raise TimeoutError(f"fire of {workflow_id} did not finish within {EXECUTION_WAIT_SECONDS}s")


def _observe(
    store: Store, log: WorkerLog, workflow_id: str, position: int, execution: Execution
) -> Observation:
    observation = Observation(
        execution=execution,
        playbook=store.playbook(workflow_id),
        workflow=store.workflow(workflow_id),
        decisions=store.decisions(execution.execution_id),
        refusals=store.refusals(execution.execution_id),
    )
    for event in log.events_since(position, workflow_id):
        _read_playbook_event(observation, event)
    return observation


def _read_playbook_event(observation: Observation, event: dict[str, Any]) -> None:
    """Fold what the playbook lifecycle said in one wide event onto the observation."""
    playbook = event.get("playbook")
    if isinstance(playbook, dict):
        if mode := playbook.get("mode"):
            observation.modes.append(str(mode))
        if reason := playbook.get("reason"):
            observation.reasons.append(str(reason))
        if isinstance(playbook.get("for_each"), dict):
            observation.for_each.append(ForEachCount.model_validate(playbook["for_each"]))
    if str(event.get("message", "")).endswith("Playbook discarded"):
        observation.discards.append(str(event.get("reason")))
