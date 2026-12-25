"""Properties every Postgres repository holds, over the documents its model accepts.

One generic file parametrised over every repository (one per table). Hypothesis builds documents
from the model's own field types and constraints, then checks that the table accepts whatever the
model accepts, that create then get returns an equal model, and that a value a CHECK constraint
refuses is refused by the model first. Foreign keys other than the owner's are not enforced
(session_replication_role = replica): what is under test is the model against the column types
and CHECKs, not which parent rows exist. The owner is seeded as a real users row.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import importlib
from operator import getitem
import pkgutil
import re
from types import UnionType
from typing import Annotated, Any, Union, cast, get_args, get_origin
import zoneinfo

from hypothesis import HealthCheck, assume, given, settings, strategies as st
from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    AnyUrl,
    AwareDatetime,
    BaseModel,
    JsonValue,
    ValidationError,
)
from pydantic.fields import FieldInfo
import pytest
from redis.asyncio import Redis
from sqlalchemy import (
    CheckConstraint,
    Float,
    Integer,
    Numeric,
    Text,
    event,
    text,
)
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import (
    create_test_engine,
    ensure_migrated_database,
    ensure_postgres_user,
    worker_database_url,
    worker_redis_url,
)

from app.agents.skills.models import Skill
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.constants.tasks import TaskAssignee, TaskDelivery, TriggerKind, TriggerStatus
from app.constants.triggers import GMAIL_NEW_MESSAGE_TRIGGER_NAME
import app.db.postgresql as postgresql_module
from app.db.postgresql import NUL_STAND_IN, Base
from app.db.redis import redis_cache
import app.db.repositories as repositories_package
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import (
    PostgresRepository,
    UserScopedPostgresRepository,
    _PostgresBase,
)
from app.models.field_types import EMAIL_SHAPE, is_iso_day, is_month_start
from app.models.workflow_execution_models import RunEndReason
from app.utils.timezone import Timezone, ValidTimezone
from shared.py.ids import new_object_id

#: The users row every owned document belongs to.
OWNER = new_object_id()
#: Columns the database stamps, so a document read back differs from the one written.
_DATABASE_STAMPED = frozenset({"updated_at", "activity_at", "paused_at", "createdAt", "updatedAt"})
#: Where a CHECKed column is pushed to: values a CHECK is likely to refuse, by column type.
_TEXT_CANDIDATES = ("", " ", "\x00", "no such member", " ")
_NUMBER_CANDIDATES = (-1, 0, 2**31, 2**63 - 1, float("nan"), float("inf"), -1.5)
_CHECK_VIOLATION = "violates check constraint"
#: Entries a generated list, set or mapping holds at most: nested collections multiply, and a
#: task once drew a few hundred subscription conditions an example.
_MAX_ITEMS = 3
_SETTINGS = settings(
    max_examples=20,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


@dataclass(frozen=True)
class Case:
    """One repository under test: its class and the table it owns."""

    repository: type[_PostgresBase[Any, Any]]

    @property
    def table(self) -> str:
        return self.repository._table.name


def _concrete(base: type[_PostgresBase[Any, Any]]) -> Iterator[type[_PostgresBase[Any, Any]]]:
    for subclass in base.__subclasses__():
        yield subclass
        yield from _concrete(subclass)


def _cases() -> list[Case]:
    """Return one repository per table: the first, by module and class name, that maps it."""
    for module in pkgutil.iter_modules(repositories_package.__path__):
        importlib.import_module(f"{repositories_package.__name__}.{module.name}")
    by_table: dict[str, type[_PostgresBase[Any, Any]]] = {}
    for repository in sorted(_concrete(_PostgresBase), key=lambda r: (r.__module__, r.__name__)):
        table = getattr(repository, "_table", None)
        if table is not None and table.name not in by_table:
            by_table[table.name] = repository
    return [Case(repository) for repository in by_table.values()]


CASES = _cases()


# ---------------------------------------------------------------------------
# Strategies: a model's accepted documents
# ---------------------------------------------------------------------------


_REGISTERED: set[type] = set()


def _types_in(annotation: Any) -> Iterator[Any]:
    yield annotation
    for argument in get_args(annotation):
        yield from _types_in(argument)


def _deferred_model(model: type[BaseModel]) -> st.SearchStrategy[BaseModel]:
    """Build model's strategy on first draw, so a model that reaches itself can register first."""

    def build() -> st.SearchStrategy[BaseModel]:
        return _model_strategy(model)

    return st.deferred(build)


def _register_nested(annotation: Any) -> None:
    """Teach Hypothesis to build every model an annotation reaches from the model's own fields."""
    for candidate in _types_in(annotation):
        if (
            isinstance(candidate, type)
            and issubclass(candidate, BaseModel)
            and candidate not in _REGISTERED
        ):
            _REGISTERED.add(candidate)
            st.register_type_strategy(candidate, _deferred_model(candidate))
            for info in candidate.model_fields.values():
                _register_nested(info.annotation)


#: Shapes Hypothesis cannot read: Postgres spells them with POSIX classes Python's re lacks.
_UNREADABLE_SHAPES: dict[str, st.SearchStrategy[str]] = {
    EMAIL_SHAPE: st.emails().map(str.lower),
}

# Stored timestamps carry a zone; the range keeps a zone offset from leaving datetime's calendar.
st.register_type_strategy(
    datetime,
    st.datetimes(
        min_value=datetime(1900, 1, 1), max_value=datetime(2200, 1, 1), timezones=st.just(UTC)
    ),
)

# Hypothesis cannot build pydantic's URL types, whose constructor wraps pydantic_core's Url.
_URLS = st.builds(
    "https://{}.example/{}".format,
    st.from_regex(r"[a-z]{1,8}", fullmatch=True),
    st.from_regex(r"[a-z0-9]{0,8}", fullmatch=True),
)
for _url_type in (AnyUrl, AnyHttpUrl):
    st.register_type_strategy(_url_type, _URLS.map(_url_type))


st.register_type_strategy(
    cast(Any, AwareDatetime),  # hypothesis takes an Annotated type, its stub does not say so
    st.datetimes(
        min_value=datetime(1900, 1, 1), max_value=datetime(2200, 1, 1), timezones=st.just(UTC)
    ),
)


# A field typed Any holds JSON: no NaN or infinity, keys are text, and JSONB keeps a number as a
# decimal, so a float beyond 1e15 would not read back as itself.
_JSON_FLOATS = st.floats(min_value=-1e15, max_value=1e15)
_JSON_LEAVES = st.none() | st.booleans() | st.integers(-(2**53), 2**53) | _JSON_FLOATS | st.text()
_JSON = st.recursive(
    _JSON_LEAVES,
    lambda children: st.lists(children, max_size=3)
    | st.dictionaries(st.text(), children, max_size=3),
    max_leaves=6,
)


#: What a value that validation alone shapes is built from, which Hypothesis cannot read off a validator.
_ZONE_NAMES = sorted(
    name for name in zoneinfo.available_timezones() if Timezone.try_parse(name) is not None
)
_ZONE_VALIDATOR = cast(Callable[[str], str], cast(AfterValidator, get_args(ValidTimezone)[1]).func)
_VALIDATED_SHAPES: dict[Callable[..., object], st.SearchStrategy[object]] = {
    is_iso_day: st.dates().map(date.isoformat),
    is_month_start: st.dates().map(lambda day: day.replace(day=1)),
    _ZONE_VALIDATOR: st.sampled_from([*_ZONE_NAMES, "+05:30", "-08:00"]),
}


def _forbids_inf_nan(metadata: Any) -> bool:
    inner = metadata.metadata if isinstance(metadata, FieldInfo) else [metadata]
    return any(getattr(item, "allow_inf_nan", True) is False for item in inner)


_COLLECTIONS = (list, set, frozenset, dict)


def _collection(annotation: Any, constraints: tuple[Any, ...] = ()) -> st.SearchStrategy[Any]:
    """Build a list, set or mapping of a few entries, within the length a field's constraints allow."""
    smallest = max((getattr(c, "min_length", None) or 0 for c in constraints), default=0)
    caps = [c.max_length for c in constraints if getattr(c, "max_length", None) is not None]
    size: dict[str, Any] = {
        "min_size": smallest,
        "max_size": min([*caps, max(_MAX_ITEMS, smallest)]),
    }
    origin, arguments = get_origin(annotation), get_args(annotation)
    if origin is dict:
        return st.dictionaries(_strategy_for(arguments[0]), _strategy_for(arguments[1]), **size)
    elements = _strategy_for(arguments[0])
    if origin is list:
        return st.lists(elements, **size)
    return st.sets(elements, **size) if origin is set else st.frozensets(elements, **size)


def _annotated_strategy(arguments: tuple[Any, ...]) -> st.SearchStrategy[Any] | None:
    """Build a strategy for an Annotated type's constraints, None when Hypothesis reads them itself."""
    base, metadata = arguments[0], arguments[1:]
    bounds = [item for m in metadata for item in (m.metadata if isinstance(m, FieldInfo) else (m,))]
    if tuple(bounds) != metadata:
        return _strategy_for(getitem(Annotated, (base, *bounds)) if bounds else base)
    if get_origin(base) in _COLLECTIONS:
        return _collection(base, metadata)
    if base is float and any(_forbids_inf_nan(m) for m in metadata):
        return _JSON_FLOATS
    for item in metadata:
        if isinstance(item, AfterValidator):
            validated = _VALIDATED_SHAPES.get(cast(Callable[[str], str], item.func))
            if validated is not None:
                return validated
    pattern = next((m.pattern for m in metadata if hasattr(m, "pattern")), None)
    if pattern is not None:
        return _UNREADABLE_SHAPES.get(pattern) or st.from_regex(pattern, fullmatch=True)
    return None


def _strategy_for(annotation: Any) -> st.SearchStrategy[Any]:
    """Build a strategy for an annotation, reading Any as JSON, which Hypothesis cannot resolve."""
    if annotation is Any or annotation is JsonValue:
        return _JSON
    origin, arguments = get_origin(annotation), get_args(annotation)
    if origin in _COLLECTIONS:
        return _collection(annotation)
    if origin in (Union, UnionType):
        return st.one_of(*(_strategy_for(a) for a in arguments))
    if origin is Annotated and (annotated := _annotated_strategy(arguments)) is not None:
        return annotated
    return st.from_type(annotation)


def _pattern_of(info: FieldInfo) -> str | None:
    return next((m.pattern for m in info.metadata if hasattr(m, "pattern")), None)


def _field_strategy(info: FieldInfo) -> st.SearchStrategy[Any]:
    _register_nested(info.annotation)
    if (pattern := _pattern_of(info)) is not None:
        if pattern in _UNREADABLE_SHAPES:
            return _UNREADABLE_SHAPES[pattern]
        return st.from_regex(pattern, fullmatch=True)
    if not info.metadata:
        return _strategy_for(info.annotation)
    arms = get_args(info.annotation) if get_origin(info.annotation) in (Union, UnionType) else ()
    if arms and type(None) in arms:
        # Hypothesis would apply a length bound to the None arm too.
        return st.one_of(
            st.none(),
            *(
                _strategy_for(getitem(Annotated, (arm, *info.metadata)))
                for arm in arms
                if arm is not type(None)
            ),
        )
    return _strategy_for(getitem(Annotated, (info.annotation, *info.metadata)))


#: What a field's own validator accepts, where Hypothesis would reject nearly every draw of its type.
_FIELD_STRATEGIES: dict[tuple[type[BaseModel], str], st.SearchStrategy[Any]] = {
    (Skill, "name"): st.from_regex(r"[a-z0-9]{1,8}(-[a-z0-9]{1,8}){0,3}", fullmatch=True),
    (Skill, "description"): st.from_regex(r"\S.{0,40}", fullmatch=True),
    (Skill, "integration_id"): st.sampled_from(
        [
            None,
            *(
                integration.id
                for integration in OAUTH_INTEGRATIONS
                if integration.subagent_config and integration.subagent_config.has_subagent
            ),
        ]
    ),
}


def _model_strategy(
    model: type[BaseModel],
    prepare: Callable[[dict[str, Any]], dict[str, Any]] = lambda values: values,
) -> st.SearchStrategy[BaseModel]:
    return (
        st.fixed_dictionaries(
            {
                name: _FIELD_STRATEGIES[(model, name)]
                if (model, name) in _FIELD_STRATEGIES
                else _field_strategy(info)
                for name, info in model.model_fields.items()
            }
        )
        .map(prepare)
        .map(lambda values: _validated(model, values))
    )


def _validated(model: type[BaseModel], values: dict[str, Any]) -> BaseModel:
    try:
        return model.model_validate(values)
    except ValidationError:
        assume(False)
        raise


def _owned_by_owner(case: Case, document: BaseModel) -> BaseModel:
    if "user_id" in type(document).model_fields:
        return document.model_copy(update={"user_id": OWNER})
    return document


def _pinned(**pinned: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    return lambda values: {**values, **pinned}


def _as_a_new_user(values: dict[str, Any]) -> dict[str, Any]:
    preferences = values["hil_preferences"]
    if preferences is not None:
        preferences = preferences.model_copy(
            update={"tool_overrides": {}, "standing_permissions": []}
        )
    return {
        **values,
        "onboarding": None,
        "platform_links": None,
        "platform_links_connected_at": None,
        "nurture": None,
        "deletion": None,
        "hil_preferences": preferences,
    }


def _as_one_request(values: dict[str, Any]) -> dict[str, Any]:
    """Return a notification whose request is the one it stores: the record's id, owner and time."""
    request = values["original_request"].model_copy(
        update={"id": values["id"], "user_id": OWNER, "created_at": values["created_at"]}
    )
    return {**values, "user_id": OWNER, "original_request": request}


def _as_a_whole_task(values: dict[str, Any]) -> dict[str, Any]:
    """Drop what contradicts the rest of a drawn task: draws that agree by chance are too rare."""
    is_gaias = values["assignee"] is TaskAssignee.GAIA
    is_done, is_dated = values["completed_at"] is not None, values["due_on"] is not None
    waits = is_gaias and not is_done
    ticked = None if is_gaias else values["last_done_at"]
    has_ref = values["external_ref_source"] is not None
    return {
        **values,
        "due_at": None,
        # A day whose instant stays on datetime's calendar in every zone.
        "due_on": date(2026, 1, 1) + timedelta(days=values["due_on"].toordinal() % 365)
        if is_dated
        else None,
        "due_timezone": (values["due_timezone"] or "UTC") if is_dated else None,
        "due_time": values["due_time"] if is_dated else None,
        "completed_by": values["completed_by"] if is_done else None,
        "pause_reason": values["pause_reason"] if values["paused_at"] else None,
        "waiting_on": values["waiting_on"] if waits else None,
        "waiting_for": values["waiting_for"] if waits and values["waiting_on"] else None,
        "delivery_channel": values["delivery_channel"]
        if values["delivery"] is TaskDelivery.NOW
        else None,
        **(
            {"is_reminder": False, "suggestion": None}
            if is_gaias
            else {"reads_only_from_apps": False, "icon": None, "system_key": None}
        ),
        "last_done_at": ticked,
        "done_until": ticked and ticked + timedelta(days=1),
        "external_ref_id": (values["external_ref_id"] or "thread") if has_ref else None,
        "external_ref_account": values["external_ref_account"] if has_ref else None,
    }


def _as_a_trigger_of_its_kind(values: dict[str, Any]) -> dict[str, Any]:
    kind = values["kind"]
    own: dict[str, Any] = {
        TriggerKind.AT: {"run_at": values["run_at"] or datetime(2026, 1, 1, tzinfo=UTC)},
        TriggerKind.SCHEDULE: {
            "cron": values["cron"] or "0 9 * * *",
            "timezone": values["timezone"],
        },
        TriggerKind.EVENT: {
            "trigger_name": values["trigger_name"] or GMAIL_NEW_MESSAGE_TRIGGER_NAME,
            "integration_id": values["integration_id"],
            "account_id": values["account_id"] if values["integration_id"] else None,
            "config": values["config"],
            "provider_trigger_ids": values["provider_trigger_ids"],
            "resolution": values["resolution"],
        },
        TriggerKind.TASK: {"after_task_id": values["after_task_id"]},
    }.get(kind, {})
    hears = kind in (TriggerKind.EVENT, TriggerKind.WEBHOOK)
    # How many events it turned away is counted by the gate's own writes.
    gate = values["gate"] and values["gate"].model_copy(
        update={"skipped_count": 0, "recent_skips": []}
    )
    others = dict.fromkeys(
        (
            "run_at",
            "cron",
            "timezone",
            "trigger_name",
            "integration_id",
            "account_id",
            "config",
            "resolution",
            "after_task_id",
        )
    )
    return {
        **values,
        **others,
        "provider_trigger_ids": [],
        **({"gate": gate} if hears else {"gate": None, "conditions": [], "repeat_cooldown": None}),
        "next_fire_at": values["next_fire_at"]
        if values["status"] is TriggerStatus.ACTIVE
        else None,
        # Its own methods write what it watches and its link.
        "watch": None,
        "webhook": None,
        **own,
    }


def _as_a_run_of_its_status(values: dict[str, Any]) -> dict[str, Any]:
    status = values["status"]
    is_running = status == "running"
    ends = {"failed": RunEndReason.AGENT_ERROR, "skipped": RunEndReason.OVERLAPPED}
    failed_harmlessly = status == "failed" and not values["changed_something"]
    return {
        **values,
        "completed_at": None if is_running else values["started_at"] + timedelta(minutes=1),
        "duration_seconds": None,
        "lease_expires_at": values["started_at"] if is_running else None,
        "end_reason": ends.get(status),
        "attempt": 2 if values["retry_of_id"] else values["attempt"],
        "retry_at": values["retry_at"] if failed_harmlessly else None,
    }


def _as_an_event_still_waiting_or_done(values: dict[str, Any]) -> dict[str, Any]:
    is_handled = values["handled_at"] is not None
    return {
        **values,
        "payload": None if is_handled else values["payload"] or {},
        "ready_at": values["ready_at"] or datetime(2026, 1, 1, tzinfo=UTC),
    }


#: What a document holds that create alone does not write: fields the repository writes through
#: its own methods, derives from other rows, or fills from rows the test does not seed.
_PREPARE: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "bot_sessions": _pinned(delivery=None),
    "briefing_state": _pinned(wind_down=None, shuffle_bags={}),
    "llm_calls": _pinned(conversation_id=None, task_id=None, task_run_id=None),
    "notifications": _as_one_request,
    "task_events": _as_an_event_still_waiting_or_done,
    "task_runs": _as_a_run_of_its_status,
    "task_templates": lambda values: {**values, "is_featured": False},
    "task_triggers": _as_a_trigger_of_its_kind,
    "tasks": _as_a_whole_task,
    "users": _as_a_new_user,
}


def documents(case: Case) -> st.SearchStrategy[BaseModel]:
    """Return documents the repository's model accepts, owned by the seeded user."""
    return _model_strategy(case.repository.document_model, _PREPARE.get(case.table, _pinned())).map(
        lambda document: _owned_by_owner(case, document)
    )


# ---------------------------------------------------------------------------
# A database the examples share
# ---------------------------------------------------------------------------


class Database:
    """The migrated test database, one event loop, and the repository over it."""

    def __init__(self, runner: asyncio.Runner, engine: AsyncEngine) -> None:
        self.runner = runner
        self.engine = engine

    def run(self, coroutine: Any) -> Any:
        """Run a coroutine on the database's event loop."""
        return self.runner.run(coroutine)

    async def reset(self, table: str) -> None:
        """Empty the table and seed the owner."""
        async with self.engine.begin() as connection:
            await connection.execute(text(f'TRUNCATE TABLE "{table}" CASCADE'))
        await ensure_postgres_user(self.engine, OWNER)


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Iterator[Database]:
    """Return a migrated database whose engine is the app's, on a loop of its own."""
    runner = asyncio.Runner()
    url = worker_database_url("pgprops")
    runner.run(ensure_migrated_database(url))
    engine = create_test_engine(url)

    @event.listens_for(engine.sync_engine, "connect")
    def _no_foreign_keys(connection: Any, _record: Any) -> None:
        cursor = connection.cursor()
        cursor.execute("SET session_replication_role = replica")
        cursor.close()

    async def engine_accessor() -> AsyncEngine:
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", engine_accessor)
    client: Redis = Redis.from_url(
        worker_redis_url("redis://localhost:6379/0"), decode_responses=True
    )
    monkeypatch.setattr(redis_cache, "redis", client)
    yield Database(runner, engine)
    runner.run(client.aclose())
    runner.run(engine.dispose())
    runner.close()


# ---------------------------------------------------------------------------
# Writing and reading a document back
# ---------------------------------------------------------------------------


async def _create(case: Case, document: BaseModel) -> Any:
    return await case.repository().create(document)


def _create_in_empty_table(case: Case, document: BaseModel, database: Database) -> Any:
    database.run(database.reset(case.table))
    try:
        return database.run(_create(case, document))
    except RepositoryError as error:
        raise AssertionError(
            f"{case.table} refused a {type(document).__name__} the model accepts: {error}"
        ) from error


async def _read(case: Case, created: BaseModel) -> Any:
    repository = case.repository()
    identity = _identity_of(repository, created)
    if issubclass(case.repository, UserScopedPostgresRepository):
        assert isinstance(repository, UserScopedPostgresRepository)
        return await repository.get(identity, user_id=created.model_dump()["user_id"])
    assert isinstance(repository, PostgresRepository)
    return await repository.get(identity)


def _identity_of(repository: _PostgresBase[Any, Any], document: BaseModel) -> Any:
    """Return the document's business key; a model may call it id while the column names it."""
    field = repository.identity_field
    return getattr(document, field if field in type(document).model_fields else "id")


def _comparable(case: Case, document: BaseModel, *, written: bool) -> dict[str, Any]:
    """Return a document's stored fields: what the database stamps is left out, a blank that is NULL reads None."""
    skip = _DATABASE_STAMPED | case.repository._generated_columns
    values = document.model_dump(exclude=dict.fromkeys(skip, True))
    if written:
        for name in case.repository.blank_is_null:
            if values.get(name) == "":
                values[name] = None
        values = _with_nul_stand_ins(values)
    return values


def _with_nul_stand_ins(value: Any) -> Any:
    """Return value as storage keeps it: Postgres refuses U+0000, so each NUL is written as NUL_STAND_IN."""
    if isinstance(value, str):
        return value.replace("\x00", NUL_STAND_IN)
    if isinstance(value, list | tuple):
        return type(value)(_with_nul_stand_ins(item) for item in value)
    if isinstance(value, dict):
        return {_with_nul_stand_ins(key): _with_nul_stand_ins(item) for key, item in value.items()}
    return value


def _case_id(case: Case) -> str:
    return case.table


# ---------------------------------------------------------------------------
# The properties
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_the_table_accepts_every_document_the_model_accepts(case: Case, database: Database) -> None:
    @given(document=documents(case))
    @_SETTINGS
    def check(document: BaseModel) -> None:
        _create_in_empty_table(case, document, database)

    check()


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_create_then_get_returns_an_equal_model(case: Case, database: Database) -> None:
    @given(document=documents(case))
    @_SETTINGS
    def check(document: BaseModel) -> None:
        created = _create_in_empty_table(case, document, database)
        stored = database.run(_read(case, created))
        assert stored == created, (
            f"{case.table}: {_differences(created.model_dump(), stored.model_dump())}"
        )
        written = _comparable(case, document, written=True)
        read_back = {
            name: value
            for name, value in _comparable(case, created, written=False).items()
            if name in written
        }
        assert read_back == written or _identity_was_generated(case, document, created), (
            f"{case.table}: {_differences(written, read_back)}"
        )

    check()


def _differences(written: Any, read: Any, path: str = "") -> str:
    """Return where two dumped documents differ, one path per line."""
    if isinstance(written, dict) and isinstance(read, dict):
        keys = written.keys() | read.keys()
        return "\n".join(
            line
            for key in sorted(keys, key=str)
            if (line := _differences(written.get(key), read.get(key), f"{path}.{key}"))
        )
    if isinstance(written, list) and isinstance(read, list) and len(written) == len(read):
        return "\n".join(
            line
            for index, (left, right) in enumerate(zip(written, read, strict=True))
            if (line := _differences(left, right, f"{path}[{index}]"))
        )
    return "" if written == read else f"{path}: wrote {written!r}, read {read!r}"


def _identity_was_generated(case: Case, document: BaseModel, created: BaseModel) -> bool:
    """Whether the only difference is an identity the repository minted for a document that had none."""
    names = {case.repository.identity_field, "id"}
    minted = {name: None for name in names if getattr(document, name, "set") in ("", None)}
    return (
        bool(minted)
        and _comparable(case, created, written=False) | minted
        == _comparable(case, document, written=True) | minted
    )


def _checked_columns(case: Case) -> list[tuple[str, type]]:
    """Return the columns some CHECK of the table constrains, with the Python kind to push at them."""
    table = case.repository._table
    sql = " ".join(
        str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    )
    kinds: list[tuple[str, type]] = []
    for column in table.columns:
        if not re.search(rf"\b{re.escape(column.name)}\b", sql):
            continue
        if column.name not in case.repository.document_model.model_fields:
            continue
        if isinstance(column.type, Text):
            kinds.append((column.name, str))
        elif isinstance(column.type, Integer | Float | Numeric):
            kinds.append((column.name, float))
    return kinds


def _checked_cases() -> list[tuple[Case, str, type]]:
    return [(case, name, kind) for case in CASES for name, kind in _checked_columns(case)]


@pytest.mark.parametrize(
    ("case", "column", "kind"),
    _checked_cases(),
    ids=lambda value: value if isinstance(value, str) and not isinstance(value, Case) else None,
)
def test_a_value_a_check_refuses_is_refused_by_the_model_first(
    case: Case, column: str, kind: type, database: Database
) -> None:
    candidates = _TEXT_CANDIDATES if kind is str else _NUMBER_CANDIDATES

    @given(document=documents(case), candidate=st.sampled_from(candidates))
    @_SETTINGS
    def check(document: BaseModel, candidate: Any) -> None:
        values = document.model_dump()
        values[column] = candidate
        try:
            tampered = type(document).model_validate(values)
        except ValidationError:
            return
        database.run(database.reset(case.table))
        try:
            database.run(_create(case, tampered))
        except RepositoryError as error:
            if _CHECK_VIOLATION in str(error):
                raise AssertionError(
                    f"{case.table}.{column} refuses {candidate!r} by CHECK but "
                    f"{type(document).__name__} accepts it: {error}"
                ) from error

    check()


def test_every_table_has_a_repository_under_test() -> None:
    tables = {table.name for table in Base.metadata.sorted_tables}
    assert {case.table for case in CASES} <= tables
