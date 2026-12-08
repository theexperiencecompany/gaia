"""Automation: workflows (with steps), their runs, playbooks, and skills."""

from collections.abc import Mapping
import re

from sqlalchemy.engine import RowMapping

from app.constants.vfs import SYSTEM_USER_ID
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.gate_skips import WORKFLOW_SKIPS
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.skills import skill_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import _step_rows, workflow_repository
from app.models.scheduler_models import DeactivationReason
from app.models.trigger_configs import CalendarEventCreatedConfig, GmailNewMessageConfig
from app.models.workflow_models import TriggerType, WorkflowDocument
from app.services.workflow.execution_service import WorkflowFireInterrupted
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.mapping.keys import CONVERSATIONS, TODOS, USERS, WORKFLOWS
from gaia_db_migration.mapping.productivity import asana_project_gid
from gaia_db_migration.normalise import drop_fields, iso_dates, parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    OnMissing,
    Reference,
    Row,
    Superseded,
    TableRows,
)

TRIGGER_CONFIG = "trigger_config"
#: The plan-quota refusal a fire recorded as a failed run before the quota was charged ahead of it.
REFUSED_FIRE_ERROR = re.compile(r"^429: .*'feature': 'trigger_workflow_executions'")
#: Top-level copies of trigger_config.cron_expression / next_run the old model kept beside it.
SCHEDULE_COPIES = ("repeat", "scheduled_at")
#: extra="allow" leftovers in trigger_config: no code reads them (design note, workflows).
DEAD_TRIGGER_KEYS = ("calendar_patterns", "trigger_slug", "integration_id")
#: Keys of the first step format, which the model has ignored on every read since it changed.
LEGACY_STEP_KEYS = frozenset(
    {"tool_name", "tool_category", "tool_inputs", "order", "executed_at", "result"}
)
#: The retired trigger types and the integration trigger each became (retire_legacy_triggers).
RETIRED_TRIGGER_SUCCESSORS: dict[str, GmailNewMessageConfig | CalendarEventCreatedConfig] = {
    "email": GmailNewMessageConfig(),
    "calendar": CalendarEventCreatedConfig(),
}


def workflow_trigger_today(document: RawDocument) -> RawDocument:
    """Bring trigger_config to today's shape: leftovers out, next_run a timestamp, Asana's gid."""
    trigger = document.get(TRIGGER_CONFIG)
    if not isinstance(trigger, Mapping):
        return document
    fields = {k: v for k, v in trigger.items() if k not in DEAD_TRIGGER_KEYS}
    if "next_run" in fields:
        fields["next_run"] = parse_iso(fields["next_run"], "trigger_config.next_run")
    if isinstance(fields.get("trigger_data"), Mapping):
        fields["trigger_data"] = asana_project_gid(fields["trigger_data"])
    return {**document, TRIGGER_CONFIG: fields}


def workflow_schedule_in_trigger(document: RawDocument) -> RawDocument:
    """Fold the top-level repeat and scheduled_at copies into trigger_config, which wins on conflict."""
    trigger = document.get(TRIGGER_CONFIG)
    folded = {k: v for k, v in document.items() if k not in SCHEDULE_COPIES}
    if not isinstance(trigger, Mapping):
        return folded
    fields = dict(trigger)
    if fields.get("cron_expression") is None and document.get("repeat") is not None:
        fields["cron_expression"] = document["repeat"]
    if fields.get("next_run") is None and document.get("scheduled_at") is not None:
        fields["next_run"] = document["scheduled_at"]
    return {**folded, TRIGGER_CONFIG: fields}


def explore_templates_inactive(document: RawDocument) -> RawDocument:
    """Switch an explore template off: it is a catalogue entry, never a live workflow."""
    if not document.get("is_explore"):
        return document
    return {**document, "activated": False}


def retired_trigger_to_successor(document: RawDocument) -> RawDocument:
    """Move a workflow on a retired trigger type to its successor, unregistered and off."""
    trigger = document.get(TRIGGER_CONFIG)
    if not isinstance(trigger, Mapping) or trigger.get("type") not in RETIRED_TRIGGER_SUCCESSORS:
        return document
    successor = RETIRED_TRIGGER_SUCCESSORS[str(trigger["type"])]
    moved: RawDocument = {
        **document,
        "activated": False,
        TRIGGER_CONFIG: {
            **trigger,
            "type": TriggerType.INTEGRATION.value,
            "trigger_name": successor.trigger_name,
            "trigger_data": successor.model_dump(mode="json"),
            "enabled": False,
            "composio_trigger_ids": [],
        },
    }
    if document.get("activated", True):
        moved["deactivated_reason"] = DeactivationReason.TRIGGER_RETIRED.value
    return moved


def workflow_delivery_from_notify_flag(document: RawDocument) -> RawDocument:
    """Map the pre-delivery notify_on_completion flag to delivery, then drop it (migrate_workflow_delivery)."""
    if "notify_on_completion" not in document and document.get("delivery") is not None:
        return document
    moved = {k: v for k, v in document.items() if k != "notify_on_completion"}
    if moved.get("delivery") is None:
        notify = document.get("notify_on_completion", True)
        moved["delivery"] = (WorkflowDelivery.NOW if notify else WorkflowDelivery.SILENT).value
    return moved


def workflow_prompt_from_description(document: RawDocument) -> RawDocument:
    """Store a promptless workflow's description as its prompt: the description is what it ran on."""
    if document.get("prompt"):
        return document
    return {**document, "prompt": document.get("description") or ""}


def workflow_steps_today(document: RawDocument) -> RawDocument:
    """Drop the first step format's keys from each step; its title and description carry over."""
    steps = document.get("steps")
    if not isinstance(steps, list):
        return document
    kept = [
        {k: v for k, v in step.items() if k not in LEGACY_STEP_KEYS}
        if isinstance(step, Mapping)
        else step
        for step in steps
    ]
    return {**document, "steps": kept}


def use_case_categories(document: RawDocument) -> Row:
    """Carry use_case_categories, a column the explore seed writes and no document model holds."""
    return {"use_case_categories": document.get("use_case_categories")}


def use_case_categories_back(document: RawDocument, row: RowMapping) -> RawDocument:
    """Put use_case_categories back into the Mongo shape; a workflow without them has no key."""
    categories = row["use_case_categories"]
    return document if categories is None else {**document, "use_case_categories": categories}


def workflow_steps(doc: WorkflowDocument, row: Row) -> TableRows:
    workflow_id = str(row["id"])
    return {
        "workflow_steps": _step_rows(workflow_id, doc.steps),
        "workflow_gate_skips": WORKFLOW_SKIPS.rows([workflow_id], doc.gate),
    }


def drop_refused_fire(document: RawDocument) -> RawDocument:
    """Drop a fire the run quota refused: it never ran, and a refusal records no run today."""
    error = document.get("error_message")
    if (
        document.get("status") == "failed"
        and isinstance(error, str)
        and REFUSED_FIRE_ERROR.match(error)
        and not document.get("conversation_id")
        and not document.get("trace")
    ):
        raise Superseded("workflow_executions: a quota refusal, not a run")
    return document


def close_dead_run(document: RawDocument) -> RawDocument:
    """Close a run its worker left running as interrupted, at its start: when it stopped is unknown.

    No run outlives the cutover's stopped workers, and Mongo's retries never closed theirs.
    """
    if document.get("status") != "running":
        return document
    return {
        **document,
        "status": "failed",
        "completed_at": document["started_at"],
        "error_message": str(WorkflowFireInterrupted()),
    }


def trace_without_subagent(document: RawDocument) -> RawDocument:
    """Drop the recorded calls' legacy subagent key (subagent_id replaced it) and store [] for no trace."""
    trace = document.get("trace")
    if trace is None:
        return {**document, "trace": []}
    if not isinstance(trace, list):
        return document
    calls = [
        {k: v for k, v in call.items() if k != "subagent"} if isinstance(call, Mapping) else call
        for call in trace
    ]
    return {**document, "trace": calls}


def _strip_legacy_call_defaults(step: object) -> object:
    if isinstance(step, list):
        return [_strip_legacy_call_defaults(child) for child in step]
    if not isinstance(step, Mapping):
        return step
    stripped: dict[str, object] = {}
    for key, value in step.items():
        if key == "handoff" and value is None:
            continue
        if key == "steps" and value == []:
            continue
        stripped[key] = _strip_legacy_call_defaults(value)
    return stripped


def playbook_steps_today(document: RawDocument) -> RawDocument:
    """Strip handoff: null and steps: [] the old single step model stored on every tool call."""
    steps = document.get("steps")
    if not isinstance(steps, list):
        return document
    return {**document, "steps": _strip_legacy_call_defaults(steps)}


def skill_updated_at(document: RawDocument) -> RawDocument:
    """Date a never-edited skill's updated_at by when it was installed."""
    if document.get("updated_at") is not None:
        return document
    return {**document, "updated_at": document.get("installed_at")}


AUTOMATION_SPECS: tuple[CollectionSpec, ...] = (
    collection(
        "workflows",
        workflow_repository,
        Rules(
            normalisers=(
                drop_fields("selected_integrations"),
                explore_templates_inactive,
                workflow_schedule_in_trigger,
                retired_trigger_to_successor,
                workflow_trigger_today,
                workflow_delivery_from_notify_flag,
                workflow_prompt_from_description,
                workflow_steps_today,
            ),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP, exempt=frozenset({SYSTEM_USER_ID})),
                Reference(("created_by",), USERS, OnMissing.NULL),
                Reference(("source_todo_id",), TODOS, OnMissing.DROP, deferred="source_todo_id"),
            ),
            dropped=frozenset({"use_case_categories", "current_step_index", "execution_logs"}),
        ),
        Shape(
            extra_columns=use_case_categories,
            back=use_case_categories_back,
            children=workflow_steps,
            child_tables=("workflow_steps", "workflow_gate_skips"),
            # Counted from workflow_executions and generated from source_todo_id now.
            not_compared=frozenset(
                {
                    "total_executions",
                    "successful_executions",
                    "last_executed_at",
                    "is_todo_workflow",
                }
            ),
        ),
    ),
    collection(
        "workflow_executions",
        workflow_executions_repository,
        Rules(
            normalisers=(drop_refused_fire, close_dead_run, trace_without_subagent),
            references=(
                Reference(("workflow_id",), WORKFLOWS, OnMissing.DROP),
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference(("conversation_id",), CONVERSATIONS, OnMissing.NULL),
            ),
        ),
        # Generated from the ms-precision dates, so it differs from Mongo's µs-measured value.
        Shape(not_compared=frozenset({"duration_seconds"})),
    ),
    collection(
        "playbooks",
        playbook_repository,
        Rules(
            normalisers=(playbook_steps_today,),
            references=(
                Reference(("workflow_id",), WORKFLOWS, OnMissing.DROP),
                Reference(("user_id",), USERS, OnMissing.DROP),
            ),
        ),
    ),
    collection(
        "skills",
        skill_repository,
        Rules(
            normalisers=(iso_dates("installed_at", "updated_at"), skill_updated_at),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP, exempt=frozenset({SYSTEM_USER_ID})),
            ),
        ),
    ),
)
