"""Repository for the workflows table and its workflow_steps rows.

Global: the scheduler scans every due workflow, webhook routing matches by Composio trigger id,
marketplace reads are public, and provisioning runs per user with no request in context. Identity
is the string business key id (wf_...). Owned reads and writes are *_for_user methods that add the
owner guard. A workflow is read in one statement: its columns, its trigger_* columns composed back
into one TriggerConfig, and its steps in order as a JSON subquery. Replacing steps rewrites every
row of the workflow in the same unit as the workflow's own write. GAIA's own templates have no
owner.

No cache: workflows are written on nearly every scheduler tick, and the cross-user scan and
routing reads are not keyed by id.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
import re
from typing import ClassVar, override

from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Select,
    Text,
    delete,
    exists,
    func,
    insert,
    literal_column,
    null,
    or_,
    select,
    true,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import Insert, aggregate_order_by
from sqlalchemy.engine import RowMapping

from app.constants.cache import WORKFLOW_LIMIT_NOTICE_PREFIX, WORKFLOW_LIMIT_NOTICE_TTL
from app.constants.triggers import TRIGGER_EVENT_STAMP_INTERVAL
from app.constants.workflows import WorkflowDelivery
from app.db.redis import redis_cache
from app.db.repositories.errors import RepositoryError
from app.db.repositories.gate_skips import WORKFLOW_SKIPS, starts_fresh, stored_gate
from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.automation import WorkflowExecutionRow, WorkflowRow, WorkflowStepRow
from app.db.tables.identity import UserRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.models.scheduler_models import (
    DeactivationReason,
    ScheduledTaskStatus,
    TaskRearm,
    _Unset,
)
from app.models.trigger_gate_models import GateSkipRecord
from app.models.workflow_models import (
    ExploreTemplate,
    PublicWorkflowRow,
    RepeatedWording,
    SystemWorkflowDefinition,
    TriggerConfig,
    TriggerType,
    WorkflowCreatorInfo,
    WorkflowDocument,
    WorkflowStep,
    WorkflowUpdate,
)
from app.utils.errors import EmptyUpdateError
from app.utils.occurrence import occurrence_bounds
from shared.py.wide_events import log

_STEPS = "steps"
_TRIGGER_CONFIG = "trigger_config"
_GATE = "gate"
_Step = WorkflowStepRow
#: The enclosing statement's workflows.id, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated.
_OUTER_WORKFLOW_ID: ColumnClause[str] = literal_column(f"{WorkflowRow.__tablename__}.id", Text)
_STEP_FIELDS = tuple(WorkflowStep.model_fields)
#: Each TriggerConfig member and the column it is stored in.
_TRIGGER_COLUMNS: dict[str, str] = {
    "type": "trigger_type",
    "trigger_name": "trigger_name",
    "trigger_data": "trigger_data",
    "composio_trigger_ids": "trigger_composio_trigger_ids",
    "cron_expression": "trigger_cron_expression",
    "timezone": "trigger_timezone",
    "next_run": "trigger_next_run",
}
_NEWEST_FIRST = [("created_at", DESCENDING)]
_TOTAL_EXECUTIONS = "total_executions"
_SUCCESSFUL_EXECUTIONS = "successful_executions"
_LAST_EXECUTED_AT = "last_executed_at"
#: What the run statistics count: a run that finished, not one in flight, skipped or stopped by the user.
_FINISHED_RUNS = ("success", "failed")
_MOST_RUN_FIRST = [(_TOTAL_EXECUTIONS, DESCENDING), ("updated_at", DESCENDING)]
_CREATOR_ID = "creator_id"
_CREATOR_NAME = "creator_name"
_CREATOR_PICTURE = "creator_picture"

# Cron-driven workflows alone carry a trigger cron; a manual, integration or todo workflow
# defaults to status scheduled with none, so the due scan leaves it out or it would re-run the
# agent every pass.
_RECURRING = (
    WorkflowRow.trigger_type == TriggerType.SCHEDULE.value,
    func.coalesce(WorkflowRow.trigger_cron_expression, "") != "",
)
# The community marketplace lists public workflows that are not explore templates; the same
# clause drives its page and its total, so the two cannot diverge.
# A slug lookup says is_public = true: Postgres does not match IS TRUE to the slug's partial index.
_COMMUNITY = (WorkflowRow.is_public.is_(True), WorkflowRow.is_explore.is_(False))
_PUBLIC_OR_EXPLORE = or_(WorkflowRow.is_public.is_(True), WorkflowRow.is_explore.is_(True))
_LIVE_INTEGRATION = (
    WorkflowRow.activated.is_(True),
    WorkflowRow.trigger_type == TriggerType.INTEGRATION.value,
)


def _liveness(activated: bool) -> dict[str, object]:
    """Return the columns that switch a workflow on or off; deactivated_at keeps when it went off."""
    went_off = None if activated else func.coalesce(WorkflowRow.deactivated_at, func.now())
    return {"activated": activated, "deactivated_at": went_off}


def _owned_by(user_id: str | None) -> ColumnElement[bool]:
    """Match the workflows of user_id; None matches GAIA's templates."""
    if user_id is None:
        return WorkflowRow.user_id.is_(None)
    return WorkflowRow.user_id == user_id


def _key_not_in(keys: Collection[str]) -> ColumnElement[bool]:
    """Match a workflow under none of keys; one with no system_workflow_key matches."""
    return or_(
        WorkflowRow.system_workflow_key.is_(None),
        WorkflowRow.system_workflow_key.not_in(sorted(keys)),
    )


def _steps_subquery() -> ColumnElement[object]:
    pairs: list[object] = []
    for name in _STEP_FIELDS:
        pairs.extend((name, getattr(_Step, name)))
    return typed_sql(
        select(func.jsonb_agg(aggregate_order_by(func.jsonb_build_object(*pairs), _Step.position)))
        .where(_Step.workflow_id == _OUTER_WORKFLOW_ID)
        .scalar_subquery()
        .label(_STEPS)
    )


def _run_statistic(
    name: str, aggregate: ColumnElement[int] | ColumnElement[datetime], *where: ColumnElement[bool]
) -> ColumnElement[object]:
    """Aggregate the outer workflow's finished runs into one labelled value."""
    return typed_sql(
        select(aggregate)
        .where(
            WorkflowExecutionRow.workflow_id == _OUTER_WORKFLOW_ID,
            WorkflowExecutionRow.status.in_(_FINISHED_RUNS),
            *where,
        )
        .scalar_subquery()
        .label(name)
    )


def _run_statistics() -> list[ColumnElement[object]]:
    """Return the run statistics of a workflow, counted from its runs so no counter can drift."""
    return [
        _run_statistic(_TOTAL_EXECUTIONS, func.count()),
        _run_statistic(
            _SUCCESSFUL_EXECUTIONS, func.count(), WorkflowExecutionRow.status == "success"
        ),
        _run_statistic(_LAST_EXECUTED_AT, func.max(WorkflowExecutionRow.started_at)),
    ]


def _trigger_values(trigger: TriggerConfig) -> dict[str, object]:
    """Return the trigger_* column values of a trigger config; trigger_data is the one JSON member."""
    # pragma: no mutate start — a trigger's members are text, numbers and StrEnums in every dump mode
    dumped = trigger.model_dump(mode="json")
    # pragma: no mutate end
    values: dict[str, object] = {
        column_name: dumped[member] for member, column_name in _TRIGGER_COLUMNS.items()
    }
    values["trigger_next_run"] = trigger.next_run
    if trigger.trigger_data is None:
        values["trigger_data"] = null()
    return values


def _trigger_config_of(row: RowMapping) -> TriggerConfig:
    return TriggerConfig.model_validate(
        {member: row[column_name] for member, column_name in _TRIGGER_COLUMNS.items()}
    )


def _step_rows(workflow_id: str, steps: Sequence[WorkflowStep]) -> list[dict[str, object]]:
    return [
        {"workflow_id": workflow_id, "position": position, **step.model_dump()}
        for position, step in enumerate(steps)
    ]


def _step_category_matches(category: str) -> ColumnElement[bool]:
    """Match a workflow with a step whose category contains category, case-insensitively and literally."""
    return exists().where(
        _Step.workflow_id == WorkflowRow.id,
        _Step.category.regexp_match(re.escape(category), "i"),
    )


def _rearm_values(rearm: TaskRearm) -> dict[str, object]:
    """Return the columns a TaskRearm writes (see TaskRearm for UNSET versus None)."""
    values: dict[str, object] = {}
    if not isinstance(rearm.scheduled_at, _Unset):
        values["trigger_next_run"] = rearm.scheduled_at
    if rearm.occurrence_count is not None:
        values["occurrence_count"] = rearm.occurrence_count
    return values


class WorkflowsRepository(PostgresRepository[WorkflowDocument, WorkflowUpdate]):
    table = WorkflowRow
    document_model = WorkflowDocument
    update_model = WorkflowUpdate
    uses_object_id = False
    composed_fields: ClassVar[frozenset[str]] = frozenset(
        {
            _STEPS,
            _TRIGGER_CONFIG,
            _GATE,
            _TOTAL_EXECUTIONS,
            _SUCCESSFUL_EXECUTIONS,
            _LAST_EXECUTED_AT,
        }
    )

    # ------------------------------------------------- row <-> document mapping

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(name) for name in _TRIGGER_COLUMNS.values()),
            _steps_subquery(),
            WORKFLOW_SKIPS.composed(
                WorkflowRow.gate, WorkflowRow.gate_skipped_count, [_OUTER_WORKFLOW_ID]
            ).label(_GATE),
            *_run_statistics(),
        ]

    @override
    def _order_by(self, sort: Sequence[tuple[str, int]]) -> list[ColumnElement[object]]:
        """Order as the base does, with total_executions ordering by its counted value."""
        ordered: list[ColumnElement[object]] = []
        for field, direction in sort:
            if field == _TOTAL_EXECUTIONS:
                counted: ColumnElement[object] = literal_column(_TOTAL_EXECUTIONS)
                ordered.append(counted.desc() if direction == DESCENDING else counted.asc())
            else:
                ordered.extend(super()._order_by([(field, direction)]))
        return ordered

    def _document_fields(self, row: RowMapping) -> dict[str, object]:
        fields: dict[str, object] = {
            name: row[self._column(name)]
            for name in WorkflowDocument.model_fields
            if name not in self.composed_fields
        }
        fields[_STEPS] = row[_STEPS] or []
        fields.update(
            {
                name: row[name]
                for name in (_TOTAL_EXECUTIONS, _SUCCESSFUL_EXECUTIONS, _LAST_EXECUTED_AT)
            }
        )
        fields[_TRIGGER_CONFIG] = _trigger_config_of(row)
        fields[_GATE] = row[_GATE]
        return fields

    @override
    def _to_model(self, row: RowMapping) -> WorkflowDocument:
        return WorkflowDocument.model_validate(self._document_fields(row))

    @override
    def _row_values(self, doc: WorkflowDocument) -> dict[str, object]:
        values = {
            **self._dump(doc),
            **_trigger_values(doc.trigger_config),
            "gate": stored_gate(doc.gate),
            "gate_skipped_count": 0 if doc.gate is None else doc.gate.skipped_count,
        }
        return values

    def _public_select(self) -> Select[tuple[object, ...]]:
        return select(
            *self._document_columns(),
            WorkflowRow.use_case_categories,
            UserRow.id.label(_CREATOR_ID),
            UserRow.name.label(_CREATOR_NAME),
            UserRow.picture.label(_CREATOR_PICTURE),
        ).select_from(
            WorkflowRow.__table__.outerjoin(UserRow, UserRow.id == WorkflowRow.created_by)
        )

    def _to_public(self, row: RowMapping) -> PublicWorkflowRow:
        fields = self._document_fields(row)
        if row[_CREATOR_ID] is not None:
            fields["creator_info"] = WorkflowCreatorInfo(
                name=row[_CREATOR_NAME], picture=row[_CREATOR_PICTURE]
            )
        categories = row[WorkflowRow.use_case_categories.key]
        if categories is not None:
            fields["use_case_categories"] = categories
        return PublicWorkflowRow.model_validate(fields)

    async def _find_public(
        self,
        *where: ColumnElement[bool],
        sort: Sequence[tuple[str, int]] = (),
        limit: int = 0,  # pragma: no mutate — only the lookup of one unique key leaves it out
        offset: int = 0,
    ) -> list[PublicWorkflowRow]:
        statement = self._public_select().where(*where).order_by(*self._order_by(sort))
        if offset:
            statement = statement.offset(offset)
        if limit:
            statement = statement.limit(limit)
        return [self._to_public(row) for row in await self._rows(statement)]

    # ------------------------------------------------- write primitives

    @override
    async def create(self, doc: WorkflowDocument) -> WorkflowDocument:
        """Insert the workflow, then its steps, in one unit."""
        return await self._create(self._insert_statement(doc), doc)

    @unit_of_work
    async def _create(self, statement: Insert, doc: WorkflowDocument) -> WorkflowDocument:
        await self._rowcount(statement)
        if doc.steps:
            await self._insert_steps(doc.id, doc.steps)
        if (skips := WORKFLOW_SKIPS.insert_all([doc.id], doc.gate)) is not None:
            await self._rowcount(skips)
        return await self._reread(doc.id)

    async def _insert_steps(self, workflow_id: str, steps: Sequence[WorkflowStep]) -> None:
        await self._rowcount(insert(_Step).values(_step_rows(workflow_id, steps)))

    async def _replace_steps(self, workflow_id: str, steps: Sequence[WorkflowStep]) -> None:
        await self._rowcount(delete(_Step).where(_Step.workflow_id == workflow_id))
        if steps:
            await self._insert_steps(workflow_id, steps)

    async def _reread(self, workflow_id: str) -> WorkflowDocument:
        stored = await self._fetch(workflow_id)
        if stored is None:
            raise RepositoryError(f"workflow {workflow_id} vanished mid-write")
        return stored

    async def _write(
        self, values: Mapping[str, object], *where: ColumnElement[bool]
    ) -> WorkflowDocument | None:
        """UPDATE the workflow where matches with values, RETURNING it; None when none qualified."""
        statement = (
            sql_update(WorkflowRow)
            .where(*where)
            .values(self._touching(values))
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    @unit_of_work
    async def _write_with_steps(
        self,
        values: Mapping[str, object],
        steps: Sequence[WorkflowStep] | None,
        *where: ColumnElement[bool],
    ) -> WorkflowDocument | None:
        """Write values and, when steps is given, replace every step row, in one unit."""
        stored = await self._write(values, *where)
        if stored is None or steps is None:
            return stored
        await self._replace_steps(stored.id, steps)
        return await self._reread(stored.id)

    def _update_values(self, update: WorkflowUpdate) -> dict[str, object]:
        values = self._dump(update, exclude_unset=True)
        if update.activated is not None:
            values.update(_liveness(update.activated))
        if update.trigger_config is not None:
            values.update(_trigger_values(update.trigger_config))
        if "gate" in update.model_fields_set:
            values["gate"] = stored_gate(update.gate)
            if starts_fresh(update.gate):
                values["gate_skipped_count"] = 0
        if not values and update.steps is None:
            raise EmptyUpdateError(
                message="update contains no fields to set",
                why="a write that changes nothing is a bug (a typo'd or empty update)",
                fix="set at least one field on the update model",
            )
        return values

    @unit_of_work
    @override
    async def _apply_update(
        self, doc_id: str, update: WorkflowUpdate, *where: ColumnElement[bool]
    ) -> WorkflowDocument | None:
        stored = await self._write_with_steps(
            self._update_values(update), update.steps, self._identity_is(doc_id), *where
        )
        if stored is None or not ("gate" in update.model_fields_set and starts_fresh(update.gate)):
            return stored
        await self._rowcount(WORKFLOW_SKIPS.clear([stored.id]))
        return await self._reread(stored.id)

    def _of_user(self, workflow_id: str, user_id: str) -> tuple[ColumnElement[bool], ...]:
        return (self._identity_is(workflow_id), _owned_by(user_id))

    # ------------------------------------------------------------------ reads

    async def get_for_user(self, workflow_id: str, user_id: str) -> WorkflowDocument | None:
        """Return a workflow by id, scoped to its owner: the owned-read path."""
        return await self._fetch(workflow_id, _owned_by(user_id))

    @staticmethod
    def _list_where(
        user_id: str,
        *,
        unlisted_keys: Collection[str],
        exclude_todo_workflows: bool,
        exclude_system_workflows: bool = False,
    ) -> list[ColumnElement[bool]]:
        """Return the one filter of a user's listed workflows, so a page and its total cannot drift."""
        where = [_owned_by(user_id), _key_not_in(unlisted_keys)]
        if exclude_todo_workflows:
            where.append(WorkflowRow.is_todo_workflow.is_(False))
        if exclude_system_workflows:
            where.append(WorkflowRow.system_workflow_key.is_(None))
        return where

    async def list_for_user(
        self,
        user_id: str,
        *,
        unlisted_keys: Collection[str],
        exclude_todo_workflows: bool = True,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[WorkflowDocument]:
        """Return a user's workflows, newest first (auto-generated todo workflows excluded by default).

        limit=None fetches every match.
        """
        where = self._list_where(
            user_id, unlisted_keys=unlisted_keys, exclude_todo_workflows=exclude_todo_workflows
        )
        return await self._find(*where, sort=_NEWEST_FIRST, limit=limit or 0, skip=offset)

    async def count_for_user(
        self,
        user_id: str,
        *,
        unlisted_keys: Collection[str],
        exclude_todo_workflows: bool = True,
        exclude_system_workflows: bool = False,
    ) -> int:
        """Total workflows a user has under list_for_user's filter.

        exclude_system_workflows also drops the auto-provisioned ones, for callers asking what
        the user authored themselves.
        """
        return await self._count(
            *self._list_where(
                user_id,
                unlisted_keys=unlisted_keys,
                exclude_todo_workflows=exclude_todo_workflows,
                exclude_system_workflows=exclude_system_workflows,
            )
        )

    async def find_by_ids(self, workflow_ids: list[str]) -> list[WorkflowDocument]:
        """Return workflows whose ids are in workflow_ids (no user scoping)."""
        if not workflow_ids:
            return []
        return await self._find(WorkflowRow.id.in_(workflow_ids))

    async def find_by_ids_for_user(
        self, workflow_ids: list[str], user_id: str
    ) -> list[WorkflowDocument]:
        """Return the user's workflows whose ids are in workflow_ids."""
        if not workflow_ids:
            return []
        return await self._find(WorkflowRow.id.in_(workflow_ids), _owned_by(user_id))

    async def find_system_workflow(
        self, user_id: str, system_workflow_key: str
    ) -> WorkflowDocument | None:
        """Return the user's system workflow for system_workflow_key (the provisioner's idempotency probe).

        A partial unique index guards concurrent creation.
        """
        return await self._find_one(
            _owned_by(user_id),
            WorkflowRow.system_workflow_key == system_workflow_key,
            WorkflowRow.system_workflow_key.is_not(None),
        )

    async def find_system_workflows(
        self, user_id: str, system_workflow_keys: Sequence[str]
    ) -> list[WorkflowDocument]:
        """Return the user's system workflows under any of system_workflow_keys."""
        return await self._find(
            _owned_by(user_id),
            WorkflowRow.system_workflow_key.in_(list(system_workflow_keys)),
            WorkflowRow.system_workflow_key.is_not(None),
        )

    async def find_live_system_workflows(self, system_workflow_key: str) -> list[WorkflowDocument]:
        """Every user's system workflow under system_workflow_key that runs or that GAIA may resume.

        A row the user switched off themselves (no deactivated_reason) is not live.
        """
        return await self._find(
            WorkflowRow.system_workflow_key == system_workflow_key,
            WorkflowRow.system_workflow_key.is_not(None),
            or_(WorkflowRow.activated.is_(True), WorkflowRow.deactivated_reason.is_not(None)),
        )

    async def get_system_workflow_for_user(
        self, workflow_id: str, user_id: str
    ) -> WorkflowDocument | None:
        """Return a user's system workflow by id: the reset-to-default load."""
        return await self._fetch(
            workflow_id, _owned_by(user_id), WorkflowRow.system_workflow_key.is_not(None)
        )

    async def find_active_integration_workflows(
        self, user_id: str, trigger_names: list[str]
    ) -> list[WorkflowDocument]:
        """Return a user's activated integration workflows for the given trigger slugs.

        The set re-registered against a fresh Composio account after a (re)connect.
        """
        if not trigger_names:
            return []
        return await self._find(
            _owned_by(user_id), *_LIVE_INTEGRATION, WorkflowRow.trigger_name.in_(trigger_names)
        )

    async def find_active_by_composio_trigger(
        self, trigger_id: str, *, trigger_name: str | None = None
    ) -> list[WorkflowDocument]:
        """Activated integration workflows under a Composio trigger_id (the webhook fan-out target).

        trigger_name narrows to one trigger slug for callers that must disambiguate (Gmail's
        poll path, where two workflows share a handler).
        """
        where = [
            *_LIVE_INTEGRATION,
            WorkflowRow.trigger_composio_trigger_ids.contains([trigger_id]),
        ]
        if trigger_name is not None:
            where.append(WorkflowRow.trigger_name == trigger_name)
        return await self._find(*where)

    async def find_brief_delivery_for_user(self, user_id: str) -> list[WorkflowDocument]:
        """Return the user's workflows whose results wait for their brief, newest first."""
        return await self._find(
            _owned_by(user_id),
            WorkflowRow.delivery == WorkflowDelivery.BRIEF.value,
            sort=_NEWEST_FIRST,
        )

    async def find_activated_for_user(
        self, user_id: str, *, excluding_keys: Collection[str]
    ) -> list[WorkflowDocument]:
        """Every activated workflow a user owns but those under excluding_keys."""
        return await self._find(
            _owned_by(user_id), WorkflowRow.activated.is_(True), _key_not_in(excluding_keys)
        )

    async def find_paused_for_reason(
        self, user_id: str, reason: DeactivationReason
    ) -> list[WorkflowDocument]:
        """Return a user's workflows the system paused for reason: the only ones an auto-resume may touch.

        A workflow the user switched off themselves carries no reason and is never matched.
        """
        return await self._find(
            _owned_by(user_id),
            WorkflowRow.activated.is_(False),
            WorkflowRow.deactivated_reason == reason.value,
        )

    async def find_stale_executing(self, cutoff: datetime) -> list[WorkflowDocument]:
        """Activated workflows wedged in EXECUTING since before cutoff (a worker died mid-fire)."""
        return await self._find(
            WorkflowRow.activated.is_(True),
            WorkflowRow.status == ScheduledTaskStatus.EXECUTING.value,
            WorkflowRow.updated_at < cutoff,
        )

    async def find_pending_before(self, current_time: datetime) -> list[WorkflowDocument]:
        """Recurring (cron) workflows that are scheduled and due at current_time.

        The due filter (status scheduled and next run <= now) is the shared scheduler
        semantics, identical to RemindersRepository's; the next run is the trigger's own.
        """
        return await self._find(
            WorkflowRow.status == ScheduledTaskStatus.SCHEDULED.value,
            WorkflowRow.trigger_next_run <= current_time,
            WorkflowRow.activated.is_(True),
            *_RECURRING,
        )

    async def count_trigger_references(
        self, composio_trigger_id: str, *, excluding_workflow_id: str | None = None
    ) -> int:
        """How many workflows still reference composio_trigger_id (safe to delete only at zero).

        excluding_workflow_id drops the workflow being deleted or updated from the count.
        """
        where = [WorkflowRow.trigger_composio_trigger_ids.contains([composio_trigger_id])]
        if excluding_workflow_id:
            where.append(WorkflowRow.id != excluding_workflow_id)
        return await self._count(*where)

    async def find_public_slug_conflict(
        self, slug: str, *, exclude_id: str | None = None
    ) -> WorkflowDocument | None:
        """Return a public workflow already holding slug (other than exclude_id), or None if free."""
        where = [WorkflowRow.slug == slug, WorkflowRow.is_public == true()]
        if exclude_id:
            where.append(WorkflowRow.id != exclude_id)
        return await self._find_one(*where)

    async def wording_repeated_in_community(
        self, user_id: str, *, title: str, description: str
    ) -> RepeatedWording:
        """Say which of these texts a community workflow of someone else already has; a blank description is nobody's."""
        # is_public == true(): Postgres does not match IS TRUE to the partial indexes.
        elsewhere = (
            WorkflowRow.is_public == true(),
            WorkflowRow.is_explore.is_(False),
            WorkflowRow.user_id.is_distinct_from(user_id),
        )
        rows = await self._rows(
            select(
                exists().where(WorkflowRow.title == title, *elsewhere).label("title"),
                exists()
                .where(
                    WorkflowRow.description == description,
                    WorkflowRow.description != "",
                    *elsewhere,
                )
                .label("description"),
            )
        )
        return RepeatedWording(**rows[0])

    # ------------------------------------------------- public marketplace reads

    async def get_public_with_creator(self, ref: str, *, by_slug: bool) -> PublicWorkflowRow | None:
        """Return a public workflow by id (by_slug=False) or slug, with its creator; None when none matches."""
        key = WorkflowRow.slug if by_slug else WorkflowRow.id
        rows = await self._find_public(key == ref, WorkflowRow.is_public == true())
        return rows[0] if rows else None

    async def find_community(self, *, limit: int, offset: int) -> list[PublicWorkflowRow]:
        """Return a page of community-marketplace workflows (public, non-explore), newest first, with creators."""
        return await self._find_public(*_COMMUNITY, sort=_NEWEST_FIRST, limit=limit, offset=offset)

    async def count_community(self) -> int:
        """Total community-marketplace workflows (matches find_community)."""
        return await self._count(*_COMMUNITY)

    async def find_public_matching(
        self, patterns: Sequence[str], *, limit: int
    ) -> list[PublicWorkflowRow]:
        """Return public templates matching any of patterns in title, description or source integration.

        Each pattern matches literally and case-insensitively. Featured first, then most-run.
        No patterns means nothing matches, not everything.
        """
        if not patterns:
            return []
        searchable = (WorkflowRow.title, WorkflowRow.description, WorkflowRow.source_integration)
        return await self._find_public(
            _PUBLIC_OR_EXPLORE,
            or_(
                *(
                    field.regexp_match(re.escape(pattern), "i")
                    for pattern in patterns
                    for field in searchable
                )
            ),
            sort=[("is_explore", DESCENDING), *_MOST_RUN_FIRST],
            limit=limit,
        )

    async def find_explore(self, *, limit: int, offset: int) -> list[PublicWorkflowRow]:
        """Return a page of explore templates, most-run first."""
        return await self._find_public(
            WorkflowRow.is_explore.is_(True), sort=_MOST_RUN_FIRST, limit=limit, offset=offset
        )

    async def count_explore(self) -> int:
        """Total explore templates (matches find_explore)."""
        return await self._count(WorkflowRow.is_explore.is_(True))

    async def find_public_by_step_category(
        self, category: str, *, limit: int, offset: int
    ) -> list[PublicWorkflowRow]:
        """Return public or explore workflows with a step in category, most-run first.

        category matches literally and case-insensitively, anywhere in a step's category.
        """
        return await self._find_public(
            _PUBLIC_OR_EXPLORE,
            _step_category_matches(category),
            sort=[("total_executions", DESCENDING), ("created_at", DESCENDING)],
            limit=limit,
            offset=offset,
        )

    async def public_step_categories(self) -> list[str]:
        """Return each distinct step category of the public and explore workflows."""
        found = await self._scalars(
            select(_Step.category).join(WorkflowRow).where(_PUBLIC_OR_EXPLORE).distinct()
        )
        return [str(category) for category in found]

    async def count_public_by_step_category(self, category: str) -> int:
        """Total workflows matching find_public_by_step_category."""
        return await self._count(_PUBLIC_OR_EXPLORE, _step_category_matches(category))

    # ----------------------------------------------------------------- writes

    async def update_for_user(
        self, workflow_id: str, user_id: str, update: WorkflowUpdate
    ) -> WorkflowDocument | None:
        """Apply update to the user's workflow; None when no matching workflow exists."""
        return await self._apply_update(workflow_id, update, _owned_by(user_id))

    async def touch(self, workflow_id: str, user_id: str) -> WorkflowDocument | None:
        """Bump only updated_at on the user's workflow (execute/generation heartbeat); None if not found."""
        return await self._write({}, *self._of_user(workflow_id, user_id))

    async def mark_error(
        self, workflow_id: str, user_id: str, *, deactivate: bool = False
    ) -> WorkflowDocument | None:
        """Record an error heartbeat (bump updated_at), optionally deactivating an unrunnable workflow."""
        values = _liveness(False) if deactivate else {}
        return await self._write(values, *self._of_user(workflow_id, user_id))

    @unit_of_work
    async def remember_gate_skip(
        self, workflow_id: str, user_id: str, skip: GateSkipRecord
    ) -> None:
        """Count skip on the user's workflow gate and keep it among the newest few."""
        counted = await self._rowcount(
            sql_update(WorkflowRow)
            .where(*self._of_user(workflow_id, user_id), WorkflowRow.gate.is_not(None))
            .values(gate_skipped_count=WorkflowRow.gate_skipped_count + 1)
        )
        if counted:
            await self._rowcount(WORKFLOW_SKIPS.insert_one([workflow_id], skip))
            await self._rowcount(WORKFLOW_SKIPS.trim([workflow_id]))

    async def set_error_message(
        self, workflow_id: str, user_id: str, message: str
    ) -> WorkflowDocument | None:
        """Persist a step-generation failure message for the status endpoint."""
        return await self._write({"error_message": message}, *self._of_user(workflow_id, user_id))

    async def set_steps(
        self,
        workflow_id: str,
        user_id: str,
        steps: list[WorkflowStep],
        *,
        deactivate: bool = False,
        integration_ids: list[str] | None = None,
    ) -> WorkflowDocument | None:
        """Replace a workflow's steps (LLM generation or regeneration).

        deactivate forces the workflow inactive when the new steps need integrations the user
        has not connected, so it cannot keep firing unrunnable.
        """
        values: dict[str, object] = {}
        if integration_ids is not None:
            values["integration_ids"] = integration_ids
        if deactivate:
            values.update(_liveness(False))
        return await self._write_with_steps(values, steps, *self._of_user(workflow_id, user_id))

    async def activate(
        self,
        workflow_id: str,
        user_id: str,
        *,
        trigger_ids: list[str],
        next_run: datetime | None,
    ) -> WorkflowDocument | None:
        """Activate the user's workflow and re-arm it idle with a freshly computed run time; None when not found."""
        return await self._write(
            {
                **_liveness(True),
                "trigger_composio_trigger_ids": trigger_ids,
                "status": ScheduledTaskStatus.SCHEDULED.value,
                "trigger_next_run": next_run,
                "deactivated_reason": None,
            },
            *self._of_user(workflow_id, user_id),
        )

    async def deactivate(
        self,
        workflow_id: str,
        user_id: str,
        *,
        reason: DeactivationReason | None = None,
        blocked_on_integrations: list[str] | None = None,
    ) -> WorkflowDocument | None:
        """Deactivate the user's workflow: disable its trigger and clear its Composio ids.

        reason marks a system pause so auto-resume can tell it from the user's own.
        blocked_on_integrations is written with the pause it explains, since a pause with no
        blockers could never resume.
        """
        values: dict[str, object] = {
            **_liveness(False),
            "trigger_composio_trigger_ids": [],
            "deactivated_reason": reason.value if reason else None,
        }
        if blocked_on_integrations is not None:
            values["blocked_on_integrations"] = blocked_on_integrations
        return await self._write(values, *self._of_user(workflow_id, user_id))

    async def note_trigger_event(self, workflow_ids: Sequence[str]) -> None:
        """Stamp trigger_last_event_at on these workflows, at most once per stamp interval each.

        By primary key (workflows_pkey).
        """
        last = WorkflowRow.trigger_last_event_at
        await self._rowcount(
            sql_update(WorkflowRow)
            .where(
                WorkflowRow.id.in_(list(workflow_ids)),
                or_(last.is_(None), last < func.now() - TRIGGER_EVENT_STAMP_INTERVAL),
            )
            .values(trigger_last_event_at=func.now())
        )

    async def claim_for_execution(
        self, workflow_id: str, *, expected_next_run: datetime | None = None
    ) -> bool:
        """Atomically claim a live, idle workflow for a fire (SCHEDULED -> EXECUTING).

        False means it is not both activated and scheduled (a recovery scan claimed it, or a
        deferred job fired after deactivation). expected_next_run pins the occurrence, refusing
        a stale deferred job that fired after a reschedule moved trigger_next_run on.
        """
        where = [
            self._identity_is(workflow_id),
            WorkflowRow.activated.is_(True),
            WorkflowRow.status == ScheduledTaskStatus.SCHEDULED.value,
        ]
        if expected_next_run is not None:
            start, end = occurrence_bounds(expected_next_run)
            where += [WorkflowRow.trigger_next_run >= start, WorkflowRow.trigger_next_run < end]
        claimed = await self._write({"status": ScheduledTaskStatus.EXECUTING.value}, *where)
        return claimed is not None

    async def set_status(
        self,
        workflow_id: str,
        status: ScheduledTaskStatus,
        *,
        user_id: str | None = None,
        rearm: TaskRearm | None = None,
    ) -> bool:
        """Set a workflow's run-state status plus the scheduler's re-arm fields.

        user_id adds the owner guard where the caller has one; the worker paths update by id alone.
        """
        where = [self._identity_is(workflow_id)]
        if user_id:
            where.append(_owned_by(user_id))
        values = {"status": status.value, **_rearm_values(rearm or TaskRearm())}
        return await self._write(values, *where) is not None

    async def set_composio_trigger_ids(
        self, workflow_id: str, trigger_ids: list[str]
    ) -> WorkflowDocument | None:
        """Repoint a workflow's registered Composio trigger ids after a resync."""
        return await self._write(
            {"trigger_composio_trigger_ids": trigger_ids}, self._identity_is(workflow_id)
        )

    async def backfill_public_slug(self, workflow_id: str, slug: str) -> WorkflowDocument | None:
        """Set slug on a public workflow only while it is still unset (the lazy backfill).

        None when another writer won the race. Raises AlreadyExistsError on a true slug
        collision; the caller retries with a fresh slug.
        """
        return await self._write(
            {"slug": slug},
            self._identity_is(workflow_id),
            func.coalesce(WorkflowRow.slug, "") == "",
        )

    async def publish(
        self, workflow_id: str, *, created_by: str, slug: str
    ) -> WorkflowDocument | None:
        """Publish a workflow to the community marketplace; raises AlreadyExistsError on a slug collision."""
        return await self._write(
            {"is_public": True, "created_by": created_by, "slug": slug},
            self._identity_is(workflow_id),
        )

    async def unpublish(self, workflow_id: str) -> WorkflowDocument | None:
        """Remove a workflow from the community marketplace."""
        return await self._write({"is_public": False}, self._identity_is(workflow_id))

    async def reset_system_workflow(
        self, workflow_id: str, definition: SystemWorkflowDefinition
    ) -> WorkflowDocument | None:
        """Re-apply a system workflow's original definition, keeping liveness, stats and created_at."""
        trigger = definition.trigger_config.model_copy(
            update={"composio_trigger_ids": definition.composio_trigger_ids}
        )
        return await self._write_with_steps(
            {
                "title": definition.title,
                "description": definition.description,
                "worded_through_seq": None,
                "titled_by_gaia": False,
                "prompt": definition.prompt,
                **_trigger_values(trigger),
            },
            definition.steps,
            self._identity_is(workflow_id),
        )

    async def delete_for_user(self, workflow_id: str, user_id: str) -> bool:
        """Delete the user's workflow; its steps, runs and playbook go with it (ON DELETE CASCADE)."""
        return await self._remove(workflow_id, _owned_by(user_id))

    @unit_of_work
    async def replace_explore_templates(
        self, templates: Sequence[ExploreTemplate], *, prune: bool
    ) -> int:
        """Replace the explore templates under each template's slug, in one unit; return how many were pruned.

        prune also deletes every explore template whose slug is not among templates.
        """
        slugs = [template.workflow.slug for template in templates]
        await self._delete_where(WorkflowRow.is_explore.is_(True), WorkflowRow.slug.in_(slugs))
        for template in templates:
            statement = self._insert_statement(template.workflow).values(
                use_case_categories=template.categories
            )
            await self._create(statement, template.workflow)
        if not prune:
            return 0
        return await self._delete_where(
            WorkflowRow.is_explore.is_(True), WorkflowRow.slug.not_in(slugs)
        )

    async def distinct_users_with_activated_workflows(self) -> list[str]:
        """Every user owning at least one activated workflow; GAIA's own templates are never activated."""
        return await self._distinct("user_id", WorkflowRow.activated.is_(True))

    async def claim_limit_notice(self, user_id: str, workflow_id: str) -> bool:
        """Whether this run may send the workflow's limit-wall notice.

        A Redis SET NX EX gate allows one notice per workflow per window, since a quota or
        budget wall is hit again by every occurrence until reset. Fails open (and logs) when
        Redis cannot answer, so a degradation is visible rather than silently repeating.
        """
        client = redis_cache.redis
        if client is None:
            return True
        try:
            acquired = await client.set(
                f"{WORKFLOW_LIMIT_NOTICE_PREFIX}{user_id}:{workflow_id}",
                "1",
                nx=True,
                ex=WORKFLOW_LIMIT_NOTICE_TTL,
            )
        except Exception as e:
            log.warning(
                "Limit-notice dedup unavailable, sending the notice anyway",
                workflow_id=workflow_id,
                user_id=user_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return True
        return bool(acquired)


workflow_repository = WorkflowsRepository()
