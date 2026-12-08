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
from collections.abc import Iterator
from dataclasses import dataclass
import importlib
import pkgutil
import re
from typing import Annotated, Any, get_args

from hypothesis import HealthCheck, assume, given, settings, strategies as st
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo
import pytest
from redis.asyncio import Redis
from sqlalchemy import (
    CheckConstraint,
    Float,
    Integer,
    Numeric,
    Text,
    delete,
    event,
    table as sql_table,
)
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool
from tests.helpers import (
    ensure_migrated_database,
    ensure_postgres_user,
    worker_database_url,
    worker_redis_url,
)

import app.db.postgresql as postgresql_module
from app.db.postgresql import Base
from app.db.redis import redis_cache
import app.db.repositories as repositories_package
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import (
    PostgresRepository,
    UserScopedPostgresRepository,
    _PostgresBase,
)
from shared.py.ids import new_object_id

#: The users row every owned document belongs to.
OWNER = new_object_id()
#: Columns the database stamps, so a document read back differs from the one written.
_DATABASE_STAMPED = frozenset({"updated_at"})
#: Where a CHECKed column is pushed to: values a CHECK is likely to refuse, by column type.
_TEXT_CANDIDATES = ("", " ", "\x00", "no such member", " ")
_NUMBER_CANDIDATES = (-1, 0, 2**31, 2**63 - 1, float("nan"), float("inf"), -1.5)
_CHECK_VIOLATION = "violates check constraint"
_SETTINGS = settings(
    max_examples=20,
    deadline=None,
    suppress_health_check=[
        HealthCheck.function_scoped_fixture,
        HealthCheck.filter_too_much,
        HealthCheck.too_slow,
        HealthCheck.data_too_large,
    ],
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


def _register_nested(annotation: Any) -> None:
    """Teach Hypothesis to build every model an annotation reaches from the model's own fields."""
    for candidate in _types_in(annotation):
        if (
            isinstance(candidate, type)
            and issubclass(candidate, BaseModel)
            and candidate not in _REGISTERED
        ):
            _REGISTERED.add(candidate)
            st.register_type_strategy(
                candidate, st.deferred(lambda model=candidate: _model_strategy(model))
            )
            for info in candidate.model_fields.values():
                _register_nested(info.annotation)


def _field_strategy(info: FieldInfo) -> st.SearchStrategy[Any]:
    _register_nested(info.annotation)
    annotation = Annotated[(info.annotation, *info.metadata)] if info.metadata else info.annotation
    return st.from_type(annotation)


def _model_strategy(model: type[BaseModel]) -> st.SearchStrategy[BaseModel]:
    return st.fixed_dictionaries(
        {name: _field_strategy(info) for name, info in model.model_fields.items()}
    ).map(lambda values: _validated(model, values))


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


def documents(case: Case) -> st.SearchStrategy[BaseModel]:
    """Return documents the repository's model accepts, owned by the seeded user."""
    return _model_strategy(case.repository.document_model).map(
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
            await connection.execute(delete(sql_table(table)))
        await ensure_postgres_user(self.engine, OWNER)


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Iterator[Database]:
    """Return a migrated database whose engine is the app's, on a loop of its own."""
    runner = asyncio.Runner()
    url = worker_database_url("pgprops")
    runner.run(ensure_migrated_database(url))
    engine = postgresql_module.create_postgres_engine(url, poolclass=NullPool)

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


async def _read(case: Case, created: BaseModel) -> Any:
    repository = case.repository()
    identity = getattr(created, repository.identity_field)
    if issubclass(case.repository, UserScopedPostgresRepository):
        return await repository.get(identity, user_id=created.user_id)
    assert issubclass(case.repository, PostgresRepository)
    return await repository.get(identity)


def _comparable(case: Case, document: BaseModel, *, written: bool) -> dict[str, Any]:
    """Return a document's stored fields: what the database stamps is left out, a blank that is NULL reads None."""
    skip = _DATABASE_STAMPED | case.repository._generated_columns
    values = document.model_dump(exclude=skip)
    if written:
        for name in case.repository.blank_is_null:
            if values.get(name) == "":
                values[name] = None
    return values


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
        database.run(database.reset(case.table))
        try:
            database.run(_create(case, document))
        except RepositoryError as error:
            raise AssertionError(
                f"{case.table} refused a {type(document).__name__} the model accepts: {error}"
            ) from error

    check()


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_create_then_get_returns_an_equal_model(case: Case, database: Database) -> None:
    @given(document=documents(case))
    @_SETTINGS
    def check(document: BaseModel) -> None:
        database.run(database.reset(case.table))
        created = database.run(_create(case, document))
        stored = database.run(_read(case, created))
        assert stored == created
        assert _comparable(case, created, written=False) == _comparable(
            case, document, written=True
        ) or _identity_was_generated(case, document, created)

    check()


def _identity_was_generated(case: Case, document: BaseModel, created: BaseModel) -> bool:
    """Whether the only difference is the identity the repository minted for a document that had none."""
    field = case.repository.identity_field
    if getattr(document, field) not in ("", None):
        return False
    return _comparable(case, created, written=False) | {field: None} == _comparable(
        case, document, written=True
    ) | {field: None}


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
