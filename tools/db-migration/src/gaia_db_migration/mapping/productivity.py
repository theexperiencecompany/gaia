"""Productivity: projects, todos (with subtasks and watches), notes, reminders, calendar, waits."""

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from typing import cast

from pymongo.database import Database
from sqlalchemy.engine import RowMapping

from app.constants.waits import WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.calendar import calendar_repository
from app.db.repositories.gate_skips import WATCH_SKIPS
from app.db.repositories.notes import note_repository
from app.db.repositories.projects import project_repository
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.todo_sql import watch_values
from app.db.repositories.todos import todo_repository
from app.db.repositories.waits import wait_repository
from app.models.field_types import first_of_each_id
from app.models.todo_models import TodoDocument
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.mapping.keys import (
    CONVERSATION_OWNERS,
    CONVERSATIONS,
    INTEGRATION_ACCOUNTS,
    INTEGRATIONS,
    PROJECTS,
    TODO_OWNERS,
    TODOS,
    USERS,
    WORKFLOW_OWNERS,
    WORKFLOWS,
)
from gaia_db_migration.normalise import drop_fields, null_empty, parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    KeySet,
    Normaliser,
    OnMissing,
    Reference,
    Row,
    Superseded,
    TableRows,
    When,
)
from shared.py.ids import is_object_id

OWNED = Reference(("user_id",), USERS, OnMissing.DROP)
ASANA_TRIGGER = "asana_task_trigger"
#: Todo fields no code reads or writes (design note, todos: dropped).
DEAD_TODO_FIELDS = ("source_email", "workflow", "workflow_status", "workflow_activated")


def asana_project_gid(trigger_data: Mapping[str, object]) -> dict[str, object]:
    """Move an Asana trigger's legacy project_id to project_gid (the read shim is gone)."""
    data = dict(trigger_data)
    if data.get("trigger_name") != ASANA_TRIGGER or "project_id" not in data:
        return data
    legacy = data.pop("project_id")
    if not data.get("project_gid"):
        data["project_gid"] = legacy
    return data


def todo_watch_asana(document: RawDocument) -> RawDocument:
    """Apply asana_project_gid to every watch's trigger_data."""
    watches = document.get("trigger_subscriptions")
    if not isinstance(watches, list):
        return document
    moved = [
        {**watch, "trigger_data": asana_project_gid(watch["trigger_data"])}
        if isinstance(watch, Mapping) and isinstance(watch.get("trigger_data"), Mapping)
        else watch
        for watch in watches
    ]
    return {**document, "trigger_subscriptions": moved}


def todo_watch_holds_dropped(document: RawDocument) -> RawDocument:
    """Drop each watch's repeat_claims: a lost hold lets at most one repeat of its subject run after cutover."""
    watches = document.get("trigger_subscriptions")
    if not isinstance(watches, list):
        return document
    kept = [
        {key: value for key, value in watch.items() if key != "repeat_claims"}
        if isinstance(watch, Mapping)
        else watch
        for watch in watches
    ]
    return {**document, "trigger_subscriptions": kept}


def todo_delivery_from_notify_flag(document: RawDocument) -> RawDocument:
    """Map the pre-delivery notify_on_run flag to delivery, then drop it (migrate_todo_delivery).

    A todo that already has delivery keeps it: the expand step already wrote it.
    """
    if "notify_on_run" not in document:
        return document
    moved = {key: value for key, value in document.items() if key != "notify_on_run"}
    if moved.get("delivery") is None:
        if not document["notify_on_run"]:
            moved["delivery"] = WorkflowDelivery.SILENT.value
        elif document.get("inbox_desk") is not None:
            moved["delivery"] = WorkflowDelivery.BRIEF.value
        else:
            moved["delivery"] = WorkflowDelivery.NOW.value
    return moved


def todo_watches_in_read_order(document: RawDocument) -> RawDocument:
    """Order a todo's watches as the table reads them back: by created_at, then id.

    Watches are matched by id, never by position, so the stored order carries nothing.
    """
    watches = document.get("trigger_subscriptions")
    if not isinstance(watches, list) or not all(isinstance(w, Mapping) for w in watches):
        return document
    ordered = sorted(
        cast("list[Mapping[str, object]]", watches),
        key=lambda watch: (str(watch.get("created_at")), str(watch.get("id"))),
    )
    return {**document, "trigger_subscriptions": ordered}


def todo_activity_at(document: RawDocument) -> RawDocument:
    """Start activity_at (the dormancy clock, new in Postgres) at the todo's last Mongo update."""
    if document.get("activity_at") is not None:
        return document
    return {**document, "activity_at": document.get("updated_at") or document.get("created_at")}


def todo_completion_in_step(document: RawDocument) -> RawDocument:
    """Date a completed todo that lacks its time by its last update, and clear an open todo's."""
    if document.get("completed"):
        if document.get("completed_at") is not None:
            return document
        completed_at = document.get("updated_at") or document.get("created_at")
        return {**document, "completed_at": completed_at}
    if document.get("completed_at") is None:
        return document
    return {**document, "completed_at": None}


def todo_references_once(document: RawDocument) -> RawDocument:
    """Keep the first of each repeated reference, as the model does (a todo references another once)."""
    references = document.get("references")
    if not isinstance(references, list):
        return document
    return {**document, "references": first_of_each_id(references)}


def todo_children(doc: TodoDocument, row: Row) -> TableRows:
    """Return a todo's subtasks (in their order), watches and Inbox desk progress as their rows."""
    todo_id = str(row["id"])
    desk = doc.inbox_desk
    return {
        "todo_subtasks": [
            {"todo_id": todo_id, "position": position, **subtask.model_dump()}
            for position, subtask in enumerate(doc.subtasks)
        ],
        "todo_references": [
            {"todo_id": todo_id, "referenced_todo_id": referenced, "position": position}
            for position, referenced in enumerate(doc.references)
        ],
        "todo_trigger_subscriptions": [
            watch_values(todo_id, watch) for watch in doc.trigger_subscriptions
        ],
        "todo_watch_gate_skips": [
            skip
            for watch in doc.trigger_subscriptions
            for skip in WATCH_SKIPS.rows([todo_id, watch.id], watch.gate)
        ],
        "todo_inbox_desk_accounts": [
            {"todo_id": todo_id, "account": account, "processed_at": processed_at}
            for account, processed_at in (desk.processed_at if desk else {}).items()
        ],
        "todo_inbox_desk_questions": [
            {"todo_id": todo_id, "question": question.value, "asked_on": date.fromisoformat(day)}
            for question, day in (desk.asked if desk else {}).items()
        ],
    }


def surplus_inboxes(inboxes: Iterable[RawDocument]) -> dict[str, str]:
    """Map each Inbox past a user's first to that first one; Mongo never held a user to one Inbox."""
    first: dict[object, tuple[datetime, str]] = {}
    surplus: dict[str, object] = {}
    for doc in inboxes:
        created = doc.get("created_at") or datetime.min.replace(tzinfo=UTC)
        mine = (created, str(doc["_id"]))
        owner = doc.get("user_id")
        if owner in first and first[owner] <= mine:
            surplus[mine[1]] = owner
            continue
        if owner in first:
            surplus[first[owner][1]] = owner
        first[owner] = mine
    return {inbox: first[owner][1] for inbox, owner in surplus.items()}


def _surplus_in(source: Database[RawDocument]) -> dict[str, str]:
    return surplus_inboxes(
        source["projects"].find({"is_default": True}, {"user_id": 1, "created_at": 1})
    )


def one_inbox_per_user(source: Database[RawDocument]) -> Normaliser:
    """Drop every Inbox past a user's first; their todos move to it (into_first_inbox)."""
    surplus = _surplus_in(source)

    def first_inbox_only(document: RawDocument) -> RawDocument:
        if str(document["_id"]) in surplus:
            raise Superseded("projects: the user's first Inbox holds this one's todos")
        return document

    return first_inbox_only


def into_first_inbox(source: Database[RawDocument]) -> Normaliser:
    """Move a todo from a user's surplus Inbox to their first one."""
    surplus = _surplus_in(source)

    def todo_in_first_inbox(document: RawDocument) -> RawDocument:
        first = surplus.get(str(document.get("project_id")))
        return document if first is None else {**document, "project_id": first}

    return todo_in_first_inbox


def no_draft_waits(document: RawDocument) -> RawDocument:
    """Drop a draft's trigger wait: a drafted workflow is created by approving it, so nothing resumes it.

    Mongo kept it under the workflow's condition, told apart by its uuid subject.
    """
    if document.get("condition") == WaitCondition.WORKFLOW_TRIGGER_CONFIGURED and not (
        is_object_id(str(document.get("subject_id")))
    ):
        raise Superseded("waits: a draft's trigger wait; approving the draft creates the workflow")
    return document


#: The table key each condition's subject names.
WAIT_SUBJECT_KEYS: dict[WaitCondition, KeySet] = {
    WaitCondition.INTEGRATION_CONNECTED: INTEGRATIONS,
    WaitCondition.WORKFLOW_TRIGGER_CONFIGURED: WORKFLOW_OWNERS,
    WaitCondition.QUESTION_ANSWERED: CONVERSATION_OWNERS,
}
#: The table key each kind of waiter names.
WAITER_KEYS: dict[WaiterKind, KeySet] = {
    WaiterKind.CHAT: CONVERSATION_OWNERS,
    WaiterKind.TODO: TODO_OWNERS,
    WaiterKind.WORKFLOW: WORKFLOW_OWNERS,
}


def _wait_reference(path: str, keys: KeySet, when: When) -> Reference:
    """Refer to a wait's subject or waiter; a wait on or for a gone row goes with it, as its key cascades."""
    paths = (path,) if len(keys.columns) == 1 else (path, "user_id")
    return Reference(paths, keys, OnMissing.DROP, when=when)


WAIT_REFERENCES: tuple[Reference, ...] = (
    *(
        _wait_reference("subject_id", keys, When("condition", condition.value))
        for condition, keys in WAIT_SUBJECT_KEYS.items()
    ),
    *(
        _wait_reference("waiter_id", keys, When("waiter", kind.value))
        for kind, keys in WAITER_KEYS.items()
    ),
)


def waits_lease(document: RawDocument) -> Row:
    """Carry the resume lease, which WaitsRepository keeps in columns no model declares."""
    return {
        "claimed_by": document.get("claimed_by"),
        "claimed_at": parse_iso(document.get("claimed_at"), "claimed_at"),
    }


def waits_lease_back(document: RawDocument, row: RowMapping) -> RawDocument:
    """Put a held resume lease back into the wait's Mongo shape."""
    if row["claimed_by"] is None:
        return document
    return {**document, "claimed_by": row["claimed_by"], "claimed_at": row["claimed_at"]}


PRODUCTIVITY_SPECS: tuple[CollectionSpec, ...] = (
    collection(
        "projects",
        project_repository,
        Rules(
            normalisers=(null_empty("description"),),
            references=(OWNED,),
            context=one_inbox_per_user,
        ),
    ),
    collection("calendar", calendar_repository, Rules(references=(OWNED,))),
    collection(
        "notes",
        note_repository,
        Rules(
            normalisers=(drop_fields("title", "description", "vector", "auto_created"),),
            references=(OWNED,),
        ),
    ),
    collection(
        "reminders",
        reminder_repository,
        Rules(
            normalisers=(drop_fields("conversation_id", "agent"),),
            references=(
                OWNED,
                Reference(("source_conversation_id",), CONVERSATIONS, OnMissing.NULL),
            ),
        ),
    ),
    collection(
        "waits",
        wait_repository,
        Rules(
            normalisers=(no_draft_waits, drop_fields("number")),
            references=(OWNED, *WAIT_REFERENCES),
            dropped=frozenset({"claimed_by", "claimed_at"}),
        ),
        Shape(extra_columns=waits_lease, back=waits_lease_back),
    ),
    collection(
        "todos",
        todo_repository,
        Rules(
            normalisers=(
                drop_fields(*DEAD_TODO_FIELDS),
                null_empty("description", "activity_content"),
                todo_delivery_from_notify_flag,
                todo_watch_asana,
                todo_watch_holds_dropped,
                todo_watches_in_read_order,
                todo_activity_at,
                todo_completion_in_step,
                todo_references_once,
            ),
            references=(
                OWNED,
                Reference(("project_id",), PROJECTS, OnMissing.DROP),
                Reference(("workflow_id",), WORKFLOWS, OnMissing.NULL),
                Reference(("source_conversation_id",), CONVERSATIONS, OnMissing.NULL),
                Reference(("parent_todo_id",), TODOS, OnMissing.DROP),
                Reference(("references",), TODOS, OnMissing.PRUNE),
                # A watch on a removed account ends with it, as the foreign key cascades.
                Reference(
                    ("trigger_subscriptions.account_id",),
                    INTEGRATION_ACCOUNTS,
                    OnMissing.DROP_ITEM,
                ),
            ),
            context=into_first_inbox,
        ),
        Shape(
            children=todo_children,
            child_tables=(
                "todo_subtasks",
                "todo_references",
                "todo_trigger_subscriptions",
                "todo_inbox_desk_accounts",
                "todo_inbox_desk_questions",
                "todo_watch_gate_skips",
            ),
        ),
    ),
)
