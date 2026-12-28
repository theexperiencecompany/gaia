"""Automation: workflows (with steps), their runs, playbooks, and skills."""

from collections.abc import Collection, Mapping
import re
from typing import cast

from pymongo.database import Database
from sqlalchemy.engine import RowMapping

from app.agents.skills.target_integration import target_integration_id
from app.constants.skills import EXECUTOR_SUBAGENT_ID
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.gate_skips import WORKFLOW_SKIPS
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.skills import skill_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import _step_rows, workflow_repository
from app.models.conversation_log_models import EntryKind
from app.models.scheduler_models import DeactivationReason
from app.models.trigger_configs import CalendarEventCreatedConfig, GmailNewMessageConfig
from app.models.workflow_execution_models import RunEndReason, RunMode
from app.models.workflow_models import TriggerType, WorkflowDocument, WorkflowOrigin
from app.services.system_workflows.runs import SYSTEM_RUNS
from app.services.workflow.execution_service import WorkflowFireInterrupted
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.mapping.keys import CONVERSATIONS, INTEGRATIONS, TODOS, USERS, WORKFLOWS
from gaia_db_migration.mapping.productivity import asana_project_gid
from gaia_db_migration.normalise import drop_fields, iso_dates, parse_iso
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    Normaliser,
    OnMissing,
    Quarantined,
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
#: Keys trigger_config no longer holds: leftovers no code read, and enabled, which activated replaced.
DEAD_TRIGGER_KEYS = ("calendar_patterns", "trigger_slug", "integration_id", "enabled")
#: How a run cut off at its job timeout was recorded (WorkflowFireTimedOut).
TIMED_OUT_ERROR = re.compile(r"^This run was stopped after \d+ minutes")
#: Keys of the first step format, which the model has ignored on every read since it changed.
LEGACY_STEP_KEYS = frozenset(
    {"tool_name", "tool_category", "tool_inputs", "order", "executed_at", "result"}
)
#: The retired trigger types and the integration trigger each became (retire_legacy_triggers).
RETIRED_TRIGGER_SUCCESSORS: dict[str, GmailNewMessageConfig | CalendarEventCreatedConfig] = {
    "email": GmailNewMessageConfig(),
    "calendar": CalendarEventCreatedConfig(),
}


#: How Mongo spelled the owner of GAIA's own templates and skills.
MONGO_SYSTEM_OWNER = "system"


def system_owned_by_no_user(document: RawDocument) -> RawDocument:
    """Store GAIA's own templates and skills under no owner."""
    if document.get("user_id") != MONGO_SYSTEM_OWNER:
        return document
    return {**document, "user_id": None}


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


def disabled_integration_trigger_stays_off(document: RawDocument) -> RawDocument:
    """Switch off an integration workflow whose trigger was disabled: activated is the one flag now.

    Only the integration finders read enabled, so a disabled one never fired while activated.
    """
    trigger = document.get(TRIGGER_CONFIG)
    if (
        not isinstance(trigger, Mapping)
        or trigger.get("enabled") is not False
        or trigger.get("type") != TriggerType.INTEGRATION.value
    ):
        return document
    return {**document, "activated": False}


def workflow_origin(document: RawDocument) -> RawDocument:
    """Name what created a workflow where its fields say: a system key, or the todo it was requested on."""
    if document.get("created_via") is not None:
        return document
    if document.get("system_workflow_key"):
        origin = WorkflowOrigin.SYSTEM
    elif document.get("source_todo_id"):
        origin = WorkflowOrigin.TODO_REQUESTED
    else:
        return document
    return {**document, "created_via": origin.value}


def workflow_wording(document: RawDocument) -> RawDocument:
    """Say who wrote a workflow's title and description, as migration 0033 does: the user or our code, else GAIA."""
    is_codes = bool(document.get("system_workflow_key") or document.get("is_explore"))
    is_gaias = document.get("created_via") in (None, WorkflowOrigin.CHAT_AGENT.value)
    worded_by_gaia = is_gaias and not is_codes
    return {
        **document,
        "worded_through_seq": 0 if worded_by_gaia else None,
        "titled_by_gaia": worded_by_gaia,
    }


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
        "end_reason": RunEndReason.INTERRUPTED.value,
    }


def run_end_reason(document: RawDocument) -> RawDocument:
    """Derive why a run that did not succeed ended; a failure no rule names is the agent's.

    Every skip on record is an overlap, the one refusal that recorded a run. A closed run
    without its time, or a skip with a different one, is closed when it began.
    """
    status = document.get("status")
    if status in ("running", "success", None):
        return document
    closed = dict(document)
    if status == "skipped" or closed.get("completed_at") is None:
        closed["completed_at"] = document["started_at"]
    if closed.get("end_reason") is not None:
        return closed
    error = document.get("error_message")
    if status == "skipped":
        reason = RunEndReason.OVERLAPPED
    elif error == str(WorkflowFireInterrupted()):
        reason = RunEndReason.INTERRUPTED
    elif isinstance(error, str) and TIMED_OUT_ERROR.match(error):
        reason = RunEndReason.TIMED_OUT
    else:
        reason = RunEndReason.AGENT_ERROR
    return {**closed, "end_reason": reason.value}


def run_mode_from(replayed: Collection[str], system_workflows: Collection[str]) -> Normaliser:
    """Name each run's path: a system pipeline, a replay its fire entry marks, else the agent."""

    def run_mode(document: RawDocument) -> RawDocument:
        if document.get("run_mode") is not None:
            return document
        if document.get("workflow_id") in system_workflows:
            mode = RunMode.SYSTEM
        elif document.get("execution_id") in replayed:
            mode = RunMode.REPLAY
        else:
            mode = RunMode.AGENT
        return {**document, "run_mode": mode.value}

    return run_mode


def run_mode_from_fires(source: Database[RawDocument]) -> Normaliser:
    """Build run_mode_from off the replayed workflow_fired entries and the system-pipeline workflows."""
    fires = source["conversation_entries"].find(
        {"kind": EntryKind.WORKFLOW_FIRED.value, "replayed": True}, {"run.execution_id": 1}
    )
    pipelines = source["workflows"].find(
        {"system_workflow_key": {"$in": sorted(SYSTEM_RUNS)}}, {"_id": 1}
    )
    return run_mode_from(
        frozenset(str(fire["run"]["execution_id"]) for fire in fires),
        frozenset(str(workflow["_id"]) for workflow in pipelines),
    )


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
    for key, value in cast("Mapping[str, object]", step).items():
        if key == "handoff" and value is None:
            continue
        if key == "steps" and value == []:
            continue
        stripped[key] = _strip_legacy_call_defaults(value)
    return stripped


#: What Mongo stored in authored_run for a recipe's playbook, which no run wrote.
LEGACY_RECIPE_AUTHOR = "recipe:"


def playbook_authored_run(document: RawDocument) -> RawDocument:
    """Move authored_run to authored_run_id; a recipe's, which no run wrote, is none."""
    authored = document.get("authored_run")
    moved = {key: value for key, value in document.items() if key != "authored_run"}
    is_run = isinstance(authored, str) and not authored.startswith(LEGACY_RECIPE_AUTHOR)
    return {**moved, "authored_run_id": authored if is_run else None}


def playbook_steps_today(document: RawDocument) -> RawDocument:
    """Strip handoff: null and steps: [] the old single step model stored on every tool call."""
    steps = document.get("steps")
    if not isinstance(steps, list):
        return document
    return {**document, "steps": _strip_legacy_call_defaults(steps)}


def skill_target_as_integration(document: RawDocument) -> RawDocument:
    """Key a skill by the integration whose agent runs it; the executor's by none."""
    keyed = {key: value for key, value in document.items() if key != "target"}
    target = str(document.get("target") or EXECUTOR_SUBAGENT_ID)
    try:
        return {**keyed, "integration_id": target_integration_id(target)}
    except ValueError as unknown:
        raise Quarantined("target: no integration's agent runs under it") from unknown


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
                system_owned_by_no_user,
                explore_templates_inactive,
                disabled_integration_trigger_stays_off,
                workflow_origin,
                workflow_wording,
                workflow_schedule_in_trigger,
                retired_trigger_to_successor,
                workflow_trigger_today,
                workflow_delivery_from_notify_flag,
                workflow_prompt_from_description,
                workflow_steps_today,
            ),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference(("created_by",), USERS, OnMissing.NULL),
                Reference(("source_todo_id",), TODOS, OnMissing.NULL, deferred="source_todo_id"),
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
            normalisers=(
                drop_refused_fire,
                close_dead_run,
                run_end_reason,
                trace_without_subagent,
            ),
            references=(
                Reference(("workflow_id",), WORKFLOWS, OnMissing.DROP),
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference(("conversation_id",), CONVERSATIONS, OnMissing.NULL),
            ),
            context=run_mode_from_fires,
        ),
        # Generated from the ms-precision dates, so it differs from Mongo's µs-measured value.
        Shape(not_compared=frozenset({"duration_seconds"})),
    ),
    collection(
        "playbooks",
        playbook_repository,
        Rules(
            normalisers=(playbook_steps_today, playbook_authored_run),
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
            normalisers=(
                iso_dates("installed_at", "updated_at"),
                skill_updated_at,
                system_owned_by_no_user,
                skill_target_as_integration,
            ),
            references=(
                Reference(("user_id",), USERS, OnMissing.DROP),
                Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),
            ),
        ),
    ),
)
