"""Repository for the todos collection.

The heaviest domain in the migration: alongside plain CRUD it carries the tracked
todo lifecycle (canvas/log bodies, scheduling, retry state), bulk operations, a
text/filter list query, three dashboard aggregations, and system-wide finders the
executor and maintenance sweep use across users. Array, positional, and $unset
mutations go through the base _apply_ops seam; bulk writes go through
_bulk_set / _bulk_delete; every read returns a typed model.
"""

from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
import re
from typing import Literal

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field

from app.constants.cache import TODO_CACHE_PREFIX
from app.constants.todos import (
    BLOCKING_LABEL,
    GAIA_TRACKED_LABEL,
    ONBOARDING_LABEL,
    TODO_STATS_LABEL_LIMIT,
    InboxDeskAsk,
)
from app.constants.trigger_gates import GATE_RECENT_SKIPS_KEPT
from app.db.repositories.cache import CachePolicy
from app.db.repositories.cached_base import CachedUserScopedRepository, cached_query
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import (
    DueRange,
    ExternalRef,
    ExternalRefSource,
    SearchMode,
    SubTask,
    SubTodoCount,
    TodoCounts,
    TodoDayWindow,
    TodoDocument,
    TodoLabelCount,
    TodoPage,
    TodoSearchParams,
    TodoStats,
    TodoUpdate,
)
from app.models.trigger_gate_models import GateSkipRecord, TriggerGate
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)


class _FacetCount(BaseModel):
    """One ``{"$count": ...}`` bucket from a ``$facet`` stage."""

    count: int = 0


class _GroupCount(BaseModel):
    """One ``{"$group": {"_id": key, "count": n}}`` row."""

    model_config = ConfigDict(populate_by_name=True)

    key: str | None = Field(default=None, alias="_id")
    count: int = 0


class _StatsFacet(BaseModel):
    total: list[_FacetCount] = Field(default_factory=list)
    completed: list[_FacetCount] = Field(default_factory=list)
    overdue: list[_FacetCount] = Field(default_factory=list)
    by_priority: list[_GroupCount] = Field(default_factory=list)
    by_project: list[_GroupCount] = Field(default_factory=list)
    pending_by_project: list[_GroupCount] = Field(default_factory=list)
    labels: list[_GroupCount] = Field(default_factory=list)


class _CountsFacet(BaseModel):
    inbox: list[_FacetCount] = Field(default_factory=list)
    today: list[_FacetCount] = Field(default_factory=list)
    upcoming: list[_FacetCount] = Field(default_factory=list)
    overdue: list[_FacetCount] = Field(default_factory=list)
    completed: list[_FacetCount] = Field(default_factory=list)


def _between(due: DueRange) -> dict[str, datetime]:
    return {"$gte": due.start, "$lte": due.end}


def _overdue_match(window: TodoDayWindow) -> dict[str, object]:
    """Match open todos due before the user's local today: the overdue rule."""
    return {"completed": False, "due_date": {"$lt": window.today_start}}


def _external_ref_filter(ref: ExternalRef) -> dict[str, object]:
    # $type keeps the query inside the partial filter; a bare equality is not, and scans.
    return {
        "external_ref.source": ref.source.value,
        "external_ref.id": {"$eq": ref.id, "$type": "string"},
    }


def _own_open_query(user_id: str) -> dict[str, object]:
    return {"user_id": user_id, "completed": False, "labels": {"$nin": [GAIA_TRACKED_LABEL]}}


def _first_count(buckets: list[_FacetCount]) -> int:
    return buckets[0].count if buckets else 0


class TodosRepository(CachedUserScopedRepository[TodoDocument, TodoUpdate]):
    """The todos collection repository (user-scoped, cached)."""

    collection_name = "todos"
    document_model = TodoDocument
    update_model = TodoUpdate
    uses_object_id = True
    cache_policy = CachePolicy(prefix=TODO_CACHE_PREFIX)

    # ------------------------------------------------------------------ reads

    async def get_by_id(self, todo_id: str) -> TodoDocument | None:
        """Fetch a todo by id with no user scoping, for the system executor which has only the id.

        Prefer get(id, user_id=...) everywhere a user is in context.
        """
        return await self._find_one({"_id": self._id_value(todo_id)})

    async def list_onboarding_todos(self, user_id: str, *, limit: int) -> list[TodoDocument]:
        """Return a user's onboarding-seeded todos, most-recently-created first."""
        return await self._find(
            {"user_id": user_id, "labels": ONBOARDING_LABEL},
            sort=[("created_at", -1)],
            limit=limit,
        )

    async def find_by_ids(self, user_id: str, todo_ids: list[str]) -> list[TodoDocument]:
        """Return the user's todos whose ids are in todo_ids (order not preserved)."""
        if not todo_ids:
            return []
        return await self._find(
            {"_id": {"$in": [self._id_value(tid) for tid in todo_ids]}, "user_id": user_id}
        )

    async def count_in_project(self, user_id: str, project_id: str) -> int:
        """How many of the user's todos belong to project_id."""
        return await self._count({"user_id": user_id, "project_id": project_id})

    async def count_for_user(self, user_id: str) -> int:
        """Total todos a user has — the feature-usage signal."""
        return await self._count({"user_id": user_id})

    def _list_filter(
        self, user_id: str, params: TodoSearchParams, inbox_project_id: str | None
    ) -> dict[str, object]:
        """Build the Mongo filter for a filtered/text list query.

        inbox_project_id is resolved by the caller (it may create the Inbox);
        when provided it is the default scope for the unfiltered main list.
        """
        query: dict[str, object] = {"user_id": user_id}

        if params.q and params.mode == SearchMode.TEXT:
            query["$or"] = [
                {"title": {"$regex": params.q, "$options": "i"}},
                {"description": {"$regex": params.q, "$options": "i"}},
                {"labels": {"$in": [params.q]}},
            ]

        if params.project_id is not None:
            query["project_id"] = params.project_id
        elif inbox_project_id is not None and params.defaults_to_inbox:
            query["project_id"] = inbox_project_id

        if params.completed is not None:
            query["completed"] = params.completed
        if params.priority:
            query["priority"] = params.priority.value
        if params.labels:
            query["labels"] = {"$in": params.labels}
        if params.parent_todo_id:
            query["parent_todo_id"] = params.parent_todo_id

        if params.has_due_date is True:
            query["due_date"] = {"$ne": None}
        elif params.has_due_date is False:
            query["due_date"] = None

        if params.due_date_start or params.due_date_end:
            date_query: dict[str, datetime] = {}
            if params.due_date_start:
                date_query["$gte"] = params.due_date_start
            if params.due_date_end:
                date_query["$lte"] = params.due_date_end
            query["due_date"] = date_query
        if params.completed_after:
            query["completed_at"] = {"$gte": params.completed_after}

        if params.overdue is True:
            query.update(_overdue_match(params.required_day_window))
        elif params.overdue is False and params.has_due_date is not False:
            query["$or"] = [
                {"due_date": None},
                {"due_date": {"$gte": params.required_day_window.today_start}},
            ]

        return query

    @cached_query(TodoPage)
    async def list_page(
        self, *, user_id: str, params: TodoSearchParams, inbox_project_id: str | None
    ) -> TodoPage:
        """Return one page of todos (newest first) plus the unpaginated total for the same filter.

        Covers text and filter queries; semantic/hybrid search is a vector
        concern handled above the repository.
        """
        query = self._list_filter(user_id, params, inbox_project_id)
        total = await self._count(query)
        skip = (params.page - 1) * params.per_page
        items = await self._find(query, sort=[("created_at", -1)], skip=skip, limit=params.per_page)
        return TodoPage(items=items, total=total)

    @cached_query(TodoStats)
    async def compute_stats(self, *, user_id: str, window: TodoDayWindow) -> TodoStats:
        """Aggregate todo statistics for a user (totals, buckets, top labels)."""
        pipeline: list[dict[str, object]] = [
            {"$match": {"user_id": user_id}},
            {
                "$facet": {
                    "total": [{"$count": "count"}],
                    "completed": [{"$match": {"completed": True}}, {"$count": "count"}],
                    "overdue": [{"$match": _overdue_match(window)}, {"$count": "count"}],
                    "by_priority": [{"$group": {"_id": "$priority", "count": {"$sum": 1}}}],
                    "by_project": [{"$group": {"_id": "$project_id", "count": {"$sum": 1}}}],
                    "pending_by_project": [
                        {"$match": {"completed": False}},
                        {"$group": {"_id": "$project_id", "count": {"$sum": 1}}},
                    ],
                    "labels": [
                        {"$match": {"completed": False}},
                        {"$unwind": "$labels"},
                        {"$group": {"_id": "$labels", "count": {"$sum": 1}}},
                        {"$sort": {"count": -1}},
                        {"$limit": TODO_STATS_LABEL_LIMIT},
                    ],
                }
            },
        ]
        facets = await self._aggregate(pipeline, _StatsFacet)
        if not facets:
            return TodoStats()
        facet = facets[0]
        total = _first_count(facet.total)
        completed = _first_count(facet.completed)
        return TodoStats(
            total=total,
            completed=completed,
            pending=total - completed,
            overdue=_first_count(facet.overdue),
            by_priority={g.key: g.count for g in facet.by_priority if g.key is not None},
            by_project={g.key: g.count for g in facet.by_project if g.key is not None},
            pending_by_project={
                g.key: g.count for g in facet.pending_by_project if g.key is not None
            },
            completion_rate=round((completed / total * 100) if total > 0 else 0, 2),
            labels=[
                TodoLabelCount(name=g.key, count=g.count) for g in facet.labels if g.key is not None
            ],
        )

    @cached_query(TodoCounts)
    async def compute_counts(
        self, *, user_id: str, inbox_project_id: str, window: TodoDayWindow
    ) -> TodoCounts:
        """Dashboard/sidebar counts (inbox, today, upcoming, overdue, completed)."""
        pipeline: list[dict[str, object]] = [
            {"$match": {"user_id": user_id}},
            {
                "$facet": {
                    "inbox": [
                        {"$match": {"project_id": inbox_project_id, "completed": False}},
                        {"$count": "count"},
                    ],
                    "today": [
                        {"$match": {"due_date": _between(window.today), "completed": False}},
                        {"$count": "count"},
                    ],
                    "upcoming": [
                        {"$match": {"due_date": _between(window.upcoming), "completed": False}},
                        {"$count": "count"},
                    ],
                    "overdue": [{"$match": _overdue_match(window)}, {"$count": "count"}],
                    "completed": [{"$match": {"completed": True}}, {"$count": "count"}],
                }
            },
        ]
        facets = await self._aggregate(pipeline, _CountsFacet)
        if not facets:
            return TodoCounts()
        facet = facets[0]
        return TodoCounts(
            inbox=_first_count(facet.inbox),
            today=_first_count(facet.today),
            upcoming=_first_count(facet.upcoming),
            overdue=_first_count(facet.overdue),
            completed=_first_count(facet.completed),
        )

    async def next_due(self, user_id: str, *, after: datetime) -> TodoDocument | None:
        """Return the open todo with the soonest due date after the given instant."""
        return await self._find_one(
            {"user_id": user_id, "completed": False, "due_date": {"$gt": after}},
            sort=[("due_date", 1)],
        )

    @cached_query(list[TodoLabelCount])
    async def top_labels(self, *, user_id: str, limit: int) -> list[TodoLabelCount]:
        """Most-used labels across a user's incomplete todos."""
        pipeline: list[dict[str, object]] = [
            {"$match": {"user_id": user_id, "completed": False}},
            {"$unwind": "$labels"},
            {"$group": {"_id": "$labels", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": limit},
            {"$project": {"name": "$_id", "count": 1, "_id": 0}},
        ]
        return await self._aggregate(pipeline, TodoLabelCount)

    @cached_query(list[TodoDocument])
    async def list_active_tracked(
        self,
        user_id: str,
        *,
        limit: int,
        labels: list[str] | None = None,
        external_ref: ExternalRef | None = None,
        parent_todo_id: str | None = None,
        top_level: bool = False,
    ) -> list[TodoDocument]:
        """Return a user's open tracked todos, most-recently-updated first.

        labels keeps todos carrying all of them; external_ref keeps the one owning that object;
        parent_todo_id keeps that todo's sub-todos; top_level drops every sub-todo.
        Cached under the user's generation, so context assembly reads Mongo once per write.
        """
        query: dict[str, object] = {
            "user_id": user_id,
            # Mongo bounds the (user_id, labels) index scan on the first $all element only.
            "labels": {"$all": [*(labels or []), GAIA_TRACKED_LABEL]},
            "completed": False,
        }
        if external_ref is not None:
            query.update(_external_ref_filter(external_ref))
        if parent_todo_id is not None:
            query["parent_todo_id"] = parent_todo_id
        elif top_level:
            query["parent_todo_id"] = None
        return await self._find(query, sort=[("updated_at", -1)], limit=limit)

    async def find_sub_todos(self, user_id: str, parent_ids: list[str]) -> list[TodoDocument]:
        """Every sub-todo, open or completed, of the given parents; uncached, for cascades."""
        return await self._find({"user_id": user_id, "parent_todo_id": {"$in": parent_ids}})

    @cached_query(dict[str, int])
    async def count_open_sub_todos(self, user_id: str, parent_ids: list[str]) -> dict[str, int]:
        """Open sub-todos per parent, for the parents that have any."""
        if not parent_ids:
            return {}
        pipeline: list[dict[str, object]] = [
            {
                "$match": {
                    "user_id": user_id,
                    "parent_todo_id": {"$in": parent_ids},
                    "completed": False,
                }
            },
            {"$group": {"_id": "$parent_todo_id", "count": {"$sum": 1}}},
        ]
        counts = await self._aggregate(pipeline, SubTodoCount)
        return {row.parent_todo_id: row.count for row in counts}

    async def list_active_gaia_tracked_since(
        self, user_id: str, *, completed_since: datetime
    ) -> list[TodoDocument]:
        """Tracked todos open or completed since completed_since — the VFS set for /workspace/gaia-tasks/."""
        return await self._find(
            {
                "user_id": user_id,
                "labels": GAIA_TRACKED_LABEL,
                "$or": [
                    {"completed": {"$ne": True}},
                    {"completed_at": {"$gte": completed_since}},
                ],
            }
        )

    async def list_active_user_todos_since(
        self, user_id: str, *, completed_since: datetime
    ) -> list[TodoDocument]:
        """Non-tracked todos open or completed since completed_since — the VFS set for /workspace/todos/."""
        return await self._find(
            {
                "user_id": user_id,
                "labels": {"$nin": [GAIA_TRACKED_LABEL]},
                "$or": [
                    {"completed": {"$ne": True}},
                    {"completed_at": {"$gte": completed_since}},
                ],
            }
        )

    async def list_completed_since(self, user_id: str, *, since: datetime) -> list[TodoDocument]:
        """Return todos completed at or after since (UTC), newest completion first.

        Used as the briefing's look-back set.
        """
        return await self._find(
            {"user_id": user_id, "completed": True, "completed_at": {"$gte": since}},
            sort=[("completed_at", -1)],
        )

    async def list_external_ref_activity_since(
        self, user_id: str, source: ExternalRefSource, *, since: datetime
    ) -> list[TodoDocument]:
        """Return the user's todos about one kind of outside object opened or completed since (UTC)."""
        return await self._find(
            {
                "user_id": user_id,
                "external_ref.source": source.value,
                "$or": [{"created_at": {"$gte": since}}, {"completed_at": {"$gte": since}}],
            }
        )

    async def list_open_user_todos(self, user_id: str, *, limit: int) -> list[TodoDocument]:
        """Return the user's own (non-tracked) open todos, most-recently-updated first."""
        return await self._find(_own_open_query(user_id), sort=[("updated_at", -1)], limit=limit)

    async def find_tracked_by_short_id(self, user_id: str, *, short_id: str) -> list[TodoDocument]:
        """Find a user's tracked todos whose ObjectId ends with short_id.

        short_id is the <slug>-<shortid> folder name under /workspace/gaia-tasks/.
        """
        if re.fullmatch(r"[0-9a-f]{8}", short_id) is None:
            return []
        return await self._find(
            {
                "user_id": user_id,
                "labels": GAIA_TRACKED_LABEL,
                "$expr": {
                    "$regexMatch": {
                        "input": {"$toString": "$_id"},
                        "regex": f"{re.escape(short_id)}$",
                    }
                },
            }
        )

    async def find_open_by_external_ref(
        self, user_id: str, ref: ExternalRef
    ) -> TodoDocument | None:
        """Return the user's open todo about ref; uncached, as a losing insert reads the winner here."""
        return await self._find_one(
            {"user_id": user_id, **_external_ref_filter(ref), "completed": False}
        )

    async def find_latest_by_external_ref(
        self, user_id: str, ref: ExternalRef
    ) -> TodoDocument | None:
        """Return the user's newest todo about ref, open or completed; uncached."""
        return await self._find_one(
            {"user_id": user_id, **_external_ref_filter(ref)}, sort=[("created_at", -1)]
        )

    async def list_open_by_external_ref_source(
        self, source: ExternalRefSource
    ) -> list[TodoDocument]:
        """Every user's open todos about one kind of outside object, for one-off migrations."""
        return await self._find({"completed": False, "external_ref.source": source.value})

    async def list_active_tracked_all_users(self, *, limit: int) -> list[TodoDocument]:
        """Every user's active tracked todos — the maintenance sweep's scan set."""
        return await self._find({"completed": False, "labels": GAIA_TRACKED_LABEL}, limit=limit)

    async def list_tracked_for_legacy_migration(
        self, *, limit: int, after_id: str | None = None
    ) -> list[TodoDocument]:
        """All tracked todos — active or completed — in id order.

        The legacy canvas to activity migration scan: completed todos can also
        carry legacy sections, and migration is idempotent, so the sweep pages
        this to a short page with the last id as cursor. after_id is always
        a cursor this method previously returned, so it is a valid identity.
        """
        filt: dict[str, object] = {"labels": GAIA_TRACKED_LABEL}
        if after_id is not None:
            filt["_id"] = {"$gt": ObjectId(after_id)}
        return await self._find(filt, sort=[("_id", 1)], limit=limit)

    async def find_active_by_composio_trigger(self, composio_trigger_id: str) -> list[TodoDocument]:
        """Every user's incomplete todos actively subscribed to composio_trigger_id (per-resource dispatch)."""
        return await self._find(
            {
                "completed": False,
                "trigger_subscriptions": {
                    "$elemMatch": {
                        "composio_trigger_ids": composio_trigger_id,
                        "status": TriggerSubscriptionStatus.ACTIVE.value,
                    }
                },
            }
        )

    async def find_active_by_user_and_trigger(
        self, user_id: str, trigger_name: str
    ) -> list[TodoDocument]:
        """One user's incomplete todos actively subscribed to trigger_name (account-level dispatch).

        For triggers (Gmail) that register no per-subscriber Composio instance
        and can only be found by user.
        """
        return await self._find(
            {
                "user_id": user_id,
                "completed": False,
                "trigger_subscriptions": {
                    "$elemMatch": {
                        "trigger_name": trigger_name,
                        "status": TriggerSubscriptionStatus.ACTIVE.value,
                    }
                },
            }
        )

    async def distinct_users_with_active_subscription(self, trigger_name: str) -> list[str]:
        """Every user id with an incomplete todo actively watching trigger_name."""
        return await self._distinct(
            "user_id",
            {
                "completed": False,
                "trigger_subscriptions": {
                    "$elemMatch": {
                        "trigger_name": trigger_name,
                        "status": TriggerSubscriptionStatus.ACTIVE.value,
                    }
                },
            },
        )

    async def find_paused_by_user_and_trigger(
        self, user_id: str, trigger_name: str
    ) -> list[TodoDocument]:
        """One user's incomplete todos paused on trigger_name (the resync set after reconnect)."""
        return await self._find(
            {
                "user_id": user_id,
                "completed": False,
                "trigger_subscriptions": {
                    "$elemMatch": {
                        "trigger_name": trigger_name,
                        "status": TriggerSubscriptionStatus.PAUSED.value,
                    }
                },
            }
        )

    async def count_trigger_references(
        self, composio_trigger_id: str, *, excluding_todo_id: str | None = None
    ) -> int:
        """How many todos still reference composio_trigger_id.

        Summed with the workflow count before deleting a Composio trigger,
        since the two consumers share trigger instances. Counts paused
        subscriptions too, since those resume on reconnect.
        """
        query: dict[str, object] = {
            "trigger_subscriptions.composio_trigger_ids": composio_trigger_id
        }
        if excluding_todo_id:
            # Todos key on ObjectId (workflows key on plain strings), so the id has
            # to go through the identity seam or the $ne matches nothing.
            query["_id"] = {"$ne": self._id_value(excluding_todo_id)}
        return await self._count(query)

    async def find_due_tracked_all_users(
        self, *, now: datetime, max_retries: int, limit: int
    ) -> list[TodoDocument]:
        """Every user's due tracked todos still under their retry budget (executor re-enqueue candidates)."""
        return await self._find(
            {
                "scheduled_at": {"$lte": now},
                "completed": False,
                "labels": GAIA_TRACKED_LABEL,
                "gaia_retry_count": {"$lt": max_retries},
                "pause_reason": None,
            },
            limit=limit,
        )

    async def list_with_expired_subscriptions(
        self, *, before: datetime, limit: int
    ) -> list[TodoDocument]:
        """Every user's open todos holding a subscription whose expires_at is at or before before."""
        return await self._find(
            {"trigger_subscriptions.expires_at": {"$lte": before}, "completed": False},
            limit=limit,
        )

    async def find_running_tracked_for_user(self, user_id: str) -> list[TodoDocument]:
        """Return a user's open tracked todos that are not paused, i.e. the ones that can still fire."""
        return await self._find(
            {
                "user_id": user_id,
                "labels": GAIA_TRACKED_LABEL,
                "completed": False,
                "pause_reason": None,
            }
        )

    async def find_paused_for_reason(
        self, user_id: str, reason: DeactivationReason
    ) -> list[TodoDocument]:
        """Return the user's tracked todos the system paused for reason."""
        return await self._find(
            {"user_id": user_id, "labels": GAIA_TRACKED_LABEL, "pause_reason": reason.value}
        )

    # ----------------------------------------------------------------- writes

    async def bulk_update(self, user_id: str, todo_ids: list[str], update: TodoUpdate) -> int:
        """Apply the same $set to many of the user's todos, returning the count modified.

        One generation bump invalidates the whole scope.
        """
        return await self._bulk_set([(tid, update) for tid in todo_ids], user_id=user_id)

    async def bulk_delete(self, user_id: str, todo_ids: list[str]) -> int:
        """Delete many of the user's todos in one round trip, returning the count deleted."""
        return await self._bulk_delete(todo_ids, user_id=user_id)

    async def delete_all_for_user(self, user_id: str) -> int:
        """Delete every todo owned by user_id (dev-data reset); returns the count."""
        return await self._delete_many({"user_id": user_id})

    async def delete_onboarding_todos(self, user_id: str) -> int:
        """Delete the user's onboarding-seeded todos; returns the count deleted."""
        return await self._delete_many({"user_id": user_id, "labels": ONBOARDING_LABEL})

    async def move_todos_to_project(
        self, user_id: str, from_project_id: str, to_project_id: str
    ) -> int:
        """Reassign every todo in from_project_id to to_project_id (project deletion falls back to Inbox)."""
        todos = await self._find({"user_id": user_id, "project_id": from_project_id})
        ids = [todo.id for todo in todos]
        return await self.bulk_update(user_id, ids, TodoUpdate(project_id=to_project_id))

    def _scoped_filter(self, todo_id: str, user_id: str) -> dict[str, object]:
        return {"_id": self._id_value(todo_id), "user_id": user_id}

    async def add_labels(
        self, todo_id: str, *, user_id: str, labels: list[str]
    ) -> TodoDocument | None:
        """Add labels to a todo without duplicating existing ones ($addToSet)."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$addToSet": {"labels": {"$each": labels}}},
        )

    async def add_references(
        self, todo_id: str, *, user_id: str, references: list[str]
    ) -> TodoDocument | None:
        """Link related past tracked todos onto references ($addToSet)."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$addToSet": {"references": {"$each": references}}},
        )

    async def record_inbox_desk_progress(
        self,
        todo_id: str,
        *,
        user_id: str,
        processed_at: Mapping[str, int],
        asked: Mapping[InboxDeskAsk, str],
    ) -> TodoDocument | None:
        """Advance an Inbox desk's account cursors and add the questions it asked; None when no such desk.

        A cursor only moves forward ($max) and an ask keeps its first day ($min), so a stale
        or repeated write never undoes a later one.
        """
        ops: dict[str, dict[str, object]] = {}
        if processed_at:
            ops["$max"] = {
                f"inbox_desk.processed_at.{account}": seconds
                for account, seconds in processed_at.items()
            }
        if asked:
            ops["$min"] = {f"inbox_desk.asked.{ask.value}": day for ask, day in asked.items()}
        if not ops:
            raise ValueError("record_inbox_desk_progress needs a cursor or an ask to record")
        return await self._apply_raw_update(
            {
                **self._scoped_filter(todo_id, user_id),
                "external_ref.source": ExternalRefSource.INBOX_DESK.value,
            },
            ops,
        )

    async def add_subtask(
        self, todo_id: str, *, user_id: str, subtask: SubTask
    ) -> TodoDocument | None:
        """Append a subtask to a todo ($push)."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$push": {"subtasks": subtask.model_dump()}},
        )

    async def remove_subtask(
        self, todo_id: str, *, user_id: str, subtask_id: str
    ) -> TodoDocument | None:
        """Remove a subtask by id ($pull)."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$pull": {"subtasks": {"id": subtask_id}}},
        )

    async def set_subtask_fields(
        self,
        todo_id: str,
        *,
        user_id: str,
        subtask_id: str,
        title: str | None = None,
        completed: bool | None = None,
    ) -> TodoDocument | None:
        """Update a single subtask's title and/or completion (positional $set)."""
        fields: dict[str, object] = {}
        if title is not None:
            fields["subtasks.$[elem].title"] = title
        if completed is not None:
            fields["subtasks.$[elem].completed"] = completed
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$set": fields},
            array_filters=[{"elem.id": subtask_id}],
        )

    async def link_workflow(
        self, todo_id: str, *, user_id: str, workflow_id: str
    ) -> TodoDocument | None:
        """Link a workflow to a classic todo: the only writer of workflow_id.

        The filter excludes tracked todos, so the refusal is atomic; None means
        the todo is missing, someone else's, or tracked.
        """
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$set": {"workflow_id": workflow_id}},
            extra_filter={"labels": {"$ne": GAIA_TRACKED_LABEL}},
        )

    async def clear_workflow_id(self, todo_id: str, *, user_id: str) -> TodoDocument | None:
        """Detach a todo's linked workflow ($unset workflow_id)."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$unset": {"workflow_id": ""}},
        )

    async def replace_note_fields(
        self,
        todo_id: str,
        user_id: str,
        *,
        update: TodoUpdate,
        expected_updated_at: datetime | None,
        touch: bool = True,
    ) -> TodoDocument | None:
        """Replace note bodies, optionally gated by expected_updated_at (compare-and-set).

        Returns None on mismatch. touch=False keeps updated_at, for a system repair
        that is not activity on the todo.
        """
        extra: dict[str, object] = {"user_id": user_id}
        if expected_updated_at is not None:
            extra["updated_at"] = expected_updated_at
        return await self._apply_update(todo_id, extra, update, touch=touch)

    async def add_trigger_subscription(
        self, todo_id: str, *, user_id: str, subscription: TriggerSubscription
    ) -> TodoDocument | None:
        """Append the watch in one atomic update unless an identical active watch is already on it.

        The todo comes back holding either this watch or that identical one, which is
        left as it was; None when the todo is missing.
        """
        watches: dict[str, object] = {"$ifNull": ["$trigger_subscriptions", []]}
        present: object = (
            {
                "$anyElementTrue": [
                    {
                        "$map": {
                            "input": watches,
                            "as": "watch",
                            "in": _same_active_watch("$$watch", subscription),
                        }
                    }
                ]
            }
            if subscription.status is TriggerSubscriptionStatus.ACTIVE
            else False
        )
        appended = {"$concatArrays": [watches, [{"$literal": subscription.model_dump()}]]}
        pipeline: list[dict[str, object]] = [
            {
                "$set": {
                    "trigger_subscriptions": {"$cond": [present, watches, appended]},
                    "updated_at": {"$cond": [present, "$updated_at", datetime.now(UTC)]},
                }
            }
        ]
        return await self._apply_pipeline_update(self._scoped_filter(todo_id, user_id), pipeline)

    async def remove_trigger_subscriptions(
        self, todo_id: str, *, user_id: str, subscription_ids: Collection[str]
    ) -> TodoDocument | None:
        """Pull these watches off the todo in one atomic update, leaving any others.

        Returns the todo as it was before the pull, so the caller sees what it removed;
        None when it held none of them.
        """
        ids = list(subscription_ids)
        before = await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$pull": {"trigger_subscriptions": {"id": {"$in": ids}}}},
            extra_filter={"trigger_subscriptions.id": {"$in": ids}},
            return_document=False,
        )
        if before is not None:
            await self._unblock_once_no_watch_is_paused(todo_id, user_id)
        return before

    async def clear_trigger_subscriptions(
        self, todo_id: str, *, user_id: str
    ) -> TodoDocument | None:
        """Drop every watch on the todo in one atomic update.

        Returns the todo as it was before, so the caller sees exactly what it dropped;
        None when it had none.
        """
        before = await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$set": {"trigger_subscriptions": []}},
            extra_filter={"trigger_subscriptions.0": {"$exists": True}},
            return_document=False,
        )
        if before is not None:
            await self._unblock_once_no_watch_is_paused(todo_id, user_id)
        return before

    async def claim_subscription_fire(
        self,
        todo_id: str,
        *,
        user_id: str,
        subscription_id: str,
        max_fires: int | None,
        now: datetime,
    ) -> int | None:
        """Count one fire of the watch unless it is spent or past its deadline; return the new count.

        One atomic update, so concurrent fires never count past max_fires. None when the
        watch is spent, expired or gone. max_fires is the watch's own, never changed once stored.
        """
        watch: dict[str, object] = {
            "id": subscription_id,
            "$or": [{"expires_at": None}, {"expires_at": {"$gt": now}}],
        }
        if max_fires is not None:
            watch["fire_count"] = {"$lt": max_fires}
        claimed = await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$inc": {"trigger_subscriptions.$[watch].fire_count": 1}},
            extra_filter={"trigger_subscriptions": {"$elemMatch": watch}},
            array_filters=[{"watch.id": subscription_id}],
        )
        if claimed is None:
            return None
        (counted,) = [s for s in claimed.trigger_subscriptions if s.id == subscription_id]
        return counted.fire_count

    async def release_subscription_fire(
        self, todo_id: str, *, user_id: str, subscription_id: str
    ) -> bool:
        """Give back one counted fire whose action failed; False when the watch is gone or uncounted."""
        released = await self._apply_raw_update_unfetched(
            self._scoped_filter(todo_id, user_id),
            {"$inc": {"trigger_subscriptions.$[watch].fire_count": -1}},
            extra_filter={
                "trigger_subscriptions": {
                    "$elemMatch": {"id": subscription_id, "fire_count": {"$gt": 0}}
                }
            },
            array_filters=[{"watch.id": subscription_id}],
        )
        return released > 0

    async def claim_subscription_repeat(
        self,
        todo_id: str,
        *,
        user_id: str,
        subscription_id: str,
        subject: str,
        now: datetime,
        holds_off: timedelta,
    ) -> bool:
        """Stamp the watch's fire for subject unless one is within holds_off; False when it is held off.

        One atomic update, so two concurrent events about one subject never both claim it.
        """
        claim = f"repeat_claims.{subject}"
        cutoff = now - holds_off
        # Pruned before the claim: this call reports the slot it takes, so a failure here
        # must leave none behind — a stranded claim holds off the subject for the window
        # with no token to release it.
        await self._prune_repeat_claims(
            todo_id,
            user_id=user_id,
            subscription_id=subscription_id,
            cutoff=cutoff,
        )
        claimed = await self._apply_raw_update_unfetched(
            self._scoped_filter(todo_id, user_id),
            {"$set": {f"trigger_subscriptions.$[watch].{claim}": now}},
            extra_filter={
                "trigger_subscriptions": {
                    "$elemMatch": {
                        "id": subscription_id,
                        # Pruned above at this same cutoff, so any claim still here is inside the hold.
                        claim: {"$exists": False},
                    }
                }
            },
            array_filters=[{"watch.id": subscription_id}],
        )
        return claimed > 0

    async def release_subscription_repeat(
        self,
        todo_id: str,
        *,
        user_id: str,
        subscription_id: str,
        subject: str,
        claimed_at: datetime,
    ) -> bool:
        """Give back the repeat claim one event took, if it is still that event's; False once another owns it."""
        claim = f"repeat_claims.{subject}"
        # pragma: no mutate start — $unset ignores its value
        unset = {f"trigger_subscriptions.$[watch].{claim}": ""}
        # pragma: no mutate end
        released = await self._apply_raw_update_unfetched(
            self._scoped_filter(todo_id, user_id),
            {"$unset": unset},
            extra_filter={
                "trigger_subscriptions": {"$elemMatch": {"id": subscription_id, claim: claimed_at}}
            },
            array_filters=[{"watch.id": subscription_id}],
        )
        return released > 0

    async def _prune_repeat_claims(
        self, todo_id: str, *, user_id: str, subscription_id: str, cutoff: datetime
    ) -> None:
        """Delete one watch's repeat claims stamped at or before cutoff, in one write.

        A pipeline update so the map is rebuilt from its own current contents: values a
        concurrent event stamped are newer than cutoff and survive.
        """
        await self._apply_pipeline_update(
            self._scoped_filter(todo_id, user_id),
            [
                {
                    # No updated_at: pruning runs on every claim attempt, held ones included,
                    # and stamping it would read as fresh activity on the todo.
                    "$set": {
                        "trigger_subscriptions": {
                            "$map": {
                                "input": "$trigger_subscriptions",
                                "as": "watch",
                                "in": {
                                    "$cond": [
                                        {"$eq": ["$$watch.id", subscription_id]},
                                        {
                                            "$mergeObjects": [
                                                "$$watch",
                                                {
                                                    "repeat_claims": {
                                                        "$arrayToObject": {
                                                            "$filter": {
                                                                "input": {
                                                                    "$objectToArray": (
                                                                        "$$watch.repeat_claims"
                                                                    )
                                                                },
                                                                "as": "claim",
                                                                "cond": {
                                                                    "$gt": ["$$claim.v", cutoff]
                                                                },
                                                            }
                                                        }
                                                    }
                                                },
                                            ]
                                        },
                                        "$$watch",
                                    ]
                                },
                            }
                        },
                    }
                }
            ],
        )

    async def pause_trigger_subscriptions(
        self, todo_id: str, *, user_id: str, subscription_ids: Collection[str]
    ) -> TodoDocument | None:
        """Mark these watches paused and label the todo blocked, in one atomic update."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {
                "$set": {
                    "trigger_subscriptions.$[watch].status": TriggerSubscriptionStatus.PAUSED.value
                },
                "$addToSet": {"labels": BLOCKING_LABEL},
            },
            array_filters=[{"watch.id": {"$in": list(subscription_ids)}}],
        )

    async def set_subscription_gate(
        self, todo_id: str, *, user_id: str, subscription_id: str, gate: TriggerGate
    ) -> TodoDocument | None:
        """Store gate on one run watch of the user's todo.

        Returns the todo after the write, or None when the todo is not the user's or
        has no execute watch with that id: only a watch that starts a run takes a gate.
        """
        watch = {"id": subscription_id, "action": SubscriptionAction.EXECUTE.value}
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$set": {"trigger_subscriptions.$[watch].gate": gate.model_dump()}},
            extra_filter={"trigger_subscriptions": {"$elemMatch": watch}},
            array_filters=[{f"watch.{field}": value for field, value in watch.items()}],
        )

    async def remember_subscription_gate_skip(
        self, *, user_id: str, subscription_id: str, skip: GateSkipRecord
    ) -> None:
        """Count skip on the gate of the user's run watch and keep it among the newest few."""
        await self._apply_raw_update(
            {"user_id": user_id},
            {
                "$push": {
                    "trigger_subscriptions.$[watch].gate.recent_skips": {
                        "$each": [skip.model_dump()],
                        "$slice": -GATE_RECENT_SKIPS_KEPT,
                    }
                },
                "$inc": {"trigger_subscriptions.$[watch].gate.skipped_count": 1},
            },
            extra_filter={
                "trigger_subscriptions": {
                    "$elemMatch": {"id": subscription_id, "gate": {"$ne": None}}
                }
            },
            array_filters=[{"watch.id": subscription_id}],
            return_document=False,
        )

    async def resume_trigger_subscriptions(
        self, todo_id: str, *, user_id: str, trigger_ids: Mapping[str, list[str]]
    ) -> TodoDocument | None:
        """Mark these watches active on their Composio ids, then unblock the todo once none is paused.

        trigger_ids maps each watch id to the instance ids it now fires on. Returns
        the todo after the resume, or None when it is missing.
        """
        fields: dict[str, object] = {}
        array_filters: list[dict[str, object]] = []
        for index, (subscription_id, composio_ids) in enumerate(trigger_ids.items()):
            watch = f"watch{index}"
            fields[f"trigger_subscriptions.$[{watch}].status"] = (
                TriggerSubscriptionStatus.ACTIVE.value
            )
            fields[f"trigger_subscriptions.$[{watch}].composio_trigger_ids"] = composio_ids
            array_filters.append({f"{watch}.id": subscription_id})
        resumed = await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$set": fields},
            array_filters=array_filters,
        )
        if resumed is None:
            return None
        unblocked = await self._unblock_once_no_watch_is_paused(todo_id, user_id)
        return unblocked or resumed

    async def _unblock_once_no_watch_is_paused(
        self, todo_id: str, user_id: str
    ) -> TodoDocument | None:
        """Drop the blocked label a paused watch set, once no paused watch is left; None if kept."""
        return await self._apply_raw_update(
            self._scoped_filter(todo_id, user_id),
            {"$pull": {"labels": BLOCKING_LABEL}},
            extra_filter={
                "labels": BLOCKING_LABEL,
                "trigger_subscriptions": {
                    "$not": {"$elemMatch": {"status": TriggerSubscriptionStatus.PAUSED.value}}
                },
            },
        )

    async def update_if_completed(
        self, todo_id: str, user_id: str, *, update: TodoUpdate
    ) -> TodoDocument | None:
        """Apply update only while the todo is still completed (compare-and-set); None otherwise."""
        return await self._apply_update(todo_id, {"user_id": user_id, "completed": True}, update)

    async def update_if_scheduled_at(
        self, todo_id: str, user_id: str, *, expected: datetime | None, update: TodoUpdate
    ) -> TodoDocument | None:
        """Apply update only while scheduled_at is still expected (compare-and-set); None otherwise."""
        return await self._apply_update(
            todo_id, {"user_id": user_id, "scheduled_at": expected}, update
        )

    async def append_text_field(
        self,
        todo_id: str,
        user_id: str,
        *,
        field: Literal["activity_content", "log_content"],
        suffix: str,
        once: str | None = None,
    ) -> TodoDocument | None:
        """Append suffix to a note body in one atomic update so concurrent appends cannot lose each other.

        Leading newlines are stripped so an append onto an empty body starts clean.
        With once, a body that already contains it is left as is, so a write
        retried after its acknowledgement was lost cannot append twice.
        """
        body: dict[str, object] = {"$ifNull": ["$" + field, ""]}
        appended: dict[str, object] = {
            "$ltrim": {"input": {"$concat": [body, suffix]}, "chars": "\n"}
        }
        value = (
            appended
            if once is None
            else {"$cond": [{"$gte": [{"$indexOfCP": [body, once]}, 0]}, body, appended]}
        )
        pipeline: list[dict[str, object]] = [
            {"$set": {field: value, "updated_at": datetime.now(UTC)}}
        ]
        return await self._apply_pipeline_update(self._scoped_filter(todo_id, user_id), pipeline)


def _same_active_watch(watch: str, subscription: TriggerSubscription) -> dict[str, object]:
    """Whether the watch expression is an active twin of subscription: the service's _same_watch, in Mongo.

    Conditions compare as sets and trigger_data ignores key order, as Python equality does.
    """
    return {
        "$and": [
            {"$eq": [f"{watch}.trigger_name", {"$literal": subscription.trigger_name}]},
            {
                "$eq": [
                    {"$ifNull": [f"{watch}.account_id", None]},
                    {"$literal": subscription.account_id},
                ]
            },
            {"$eq": [f"{watch}.action", {"$literal": subscription.action.value}]},
            {"$eq": [f"{watch}.match", {"$literal": subscription.match.value}]},
            {"$eq": [f"{watch}.cooldown_seconds", subscription.cooldown_seconds]},
            {
                "$eq": [
                    {"$ifNull": [f"{watch}.repeat_cooldown", None]},
                    {
                        "$literal": repeat.model_dump()
                        if (repeat := subscription.repeat_cooldown)
                        else None
                    },
                ]
            },
            {"$eq": [f"{watch}.status", TriggerSubscriptionStatus.ACTIVE.value]},
            {
                "$setEquals": [
                    {"$ifNull": [f"{watch}.conditions", []]},
                    {"$literal": [c.model_dump() for c in subscription.conditions]},
                ]
            },
            {
                "$setEquals": [
                    {"$objectToArray": {"$ifNull": [f"{watch}.trigger_data", {}]}},
                    {"$objectToArray": {"$literal": subscription.trigger_data}},
                ]
            },
        ]
    }


todo_repository = TodosRepository()
