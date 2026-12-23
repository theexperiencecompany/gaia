"""The Postgres half of the cutover catch-up, on real databases in prod's old shape.

The mirror and the target start from the same rows (the pre-copy); the target is migrated to
head as the pre-copy leaves it. Then the source (prod) changes, and the catch-up must bring the
target to what a full run over the changed source would give.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
import json
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from gaia_db_migration.native_catchup import Diff, catch_up, diff
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest
from sqlalchemy.pool import NullPool
from tests.helpers import worker_database_url

from app.agents.core.graph_builder.checkpointer_manager import migrate_langgraph_tables
from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import validate_constraints
from app.db.schema_release import migrate_schema

USER = "6812f0b3c9a14e2b7d5a91cc"
#: Native tables as the build before Alembic created them: varchar keys, entries as JSONB.
#: Seeded timestamps are fixed, so the mirror and the source checksum a row the same.
OLD_SHAPE = (
    "CREATE TABLE memories (id uuid PRIMARY KEY, user_id varchar NOT NULL,"
    " kind varchar(20) NOT NULL, content text NOT NULL, category_path varchar(255) NOT NULL,"
    " occurred_start timestamptz, occurred_end timestamptz, mentioned_at timestamptz NOT NULL,"
    " version integer NOT NULL, is_latest boolean NOT NULL, parent_id uuid, root_id uuid,"
    " relation_type varchar(20), is_forgotten boolean NOT NULL, forget_after timestamptz,"
    " forget_reason varchar(200), source_type varchar(20) NOT NULL, source_id varchar,"
    " importance double precision NOT NULL, metadata_json jsonb NOT NULL,"
    " search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,"
    " created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,"
    " shelf_life varchar(20) NOT NULL DEFAULT 'durable')",
    "CREATE TABLE memory_entities (id uuid PRIMARY KEY, user_id varchar NOT NULL,"
    " name varchar NOT NULL, name_lower varchar NOT NULL, entity_type varchar(20) NOT NULL,"
    " created_at timestamptz NOT NULL, CONSTRAINT uq_memory_entities_user_name"
    " UNIQUE (user_id, name_lower))",
    "CREATE TABLE memory_entity_links (memory_id uuid NOT NULL REFERENCES memories (id)"
    " ON DELETE CASCADE, entity_id uuid NOT NULL REFERENCES memory_entities (id)"
    " ON DELETE CASCADE, PRIMARY KEY (memory_id, entity_id))",
    "CREATE TABLE memory_episodes (id uuid PRIMARY KEY, user_id varchar NOT NULL,"
    " date date NOT NULL, summary text, entries jsonb NOT NULL DEFAULT '[]',"
    " created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,"
    " CONSTRAINT uq_memory_episodes_user_date UNIQUE (user_id, date))",
    # Dropped by 0002_schema: nothing of it reaches the target.
    "CREATE TABLE oauth_tokens (id serial PRIMARY KEY, user_id varchar NOT NULL, token text)",
)
INSERT_MEMORY = (
    "INSERT INTO memories (id, user_id, kind, content, category_path, mentioned_at, version,"
    " is_latest, parent_id, root_id, relation_type, is_forgotten, source_type, source_id,"
    " importance, metadata_json, created_at, updated_at) VALUES (%(id)s, %(user)s, 'fact',"
    " %(content)s, 'work/projects', '2026-12-01T00:00:00Z'::timestamptz, 1, true, %(parent)s, %(root)s,"
    " CASE WHEN %(parent)s::uuid IS NULL THEN NULL ELSE 'updates' END, false, 'conversation',"
    " %(source)s, 0.5, '{\"k\": 1}', '2026-12-01T00:00:00Z'::timestamptz - make_interval(hours => %(age)s), '2026-12-01T00:00:00Z'::timestamptz)"
)
INSERT_EPISODE = (
    "INSERT INTO memory_episodes (id, user_id, date, summary, entries, created_at, updated_at)"
    " VALUES (%(id)s, %(user)s, %(date)s, 'a day', %(entries)s, '2026-12-01T00:00:00Z'::timestamptz, '2026-12-01T00:00:00Z'::timestamptz)"
)
INSERT_CHECKPOINT = (
    "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, type, checkpoint, metadata)"
    " VALUES (%(thread)s, '', %(id)s, 'msgpack', %(body)s, '{}')"
)


@dataclass(frozen=True)
class Databases:
    mirror: str
    source: str
    target: str
    template: str


async def _admin(url: str) -> psycopg.AsyncConnection[tuple[object, ...]]:
    return await psycopg.AsyncConnection.connect(
        urlunsplit(urlsplit(url)._replace(path="/postgres")), autocommit=True
    )


async def _recreate(url: str) -> None:
    async with await _admin(url) as admin:
        name = urlsplit(url).path.lstrip("/")
        await admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


async def _drop(url: str) -> None:
    async with await _admin(url) as admin:
        await admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(urlsplit(url).path.lstrip("/"))
            )
        )


async def _run(url: str, *statements: tuple[str, dict[str, object]]) -> None:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as connection:
        for statement, params in statements:
            await connection.execute(statement.encode(), params)


async def _rows(
    url: str, query: str, params: dict[str, object] | None = None
) -> list[tuple[object, ...]]:
    async with await psycopg.AsyncConnection.connect(url) as connection:
        return await (await connection.execute(query.encode(), params)).fetchall()


@pytest.fixture
async def databases() -> AsyncIterator[Databases]:
    """Return four databases in prod's old shape: the mirror, the source, the target and the scratch template."""
    found = Databases(
        *(worker_database_url(f"catchup_{role}") for role in Databases.__annotations__)
    )
    for url in (found.mirror, found.source, found.target, found.template):
        await _recreate(url)
        await _run(url, *((statement, {}) for statement in OLD_SHAPE))
        await migrate_langgraph_tables(url)
    yield found
    for url in (found.mirror, found.source, found.target, found.template):
        await _drop(url)
    await _drop(f"{found.template}_scratch")


async def _precopy(databases: Databases, *rows: tuple[str, dict[str, object]]) -> None:
    """Load the same rows into the mirror, the source and the target, then bring the target to head."""
    for url in (databases.mirror, databases.source, databases.target):
        await _run(url, *rows)
    await migrate_schema(databases.target)
    await _run(
        databases.target,
        ("INSERT INTO users (id, email) VALUES (%(id)s, 'u@example.com')", {"id": USER}),
    )
    engine = create_postgres_engine(databases.target, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(validate_constraints)
    finally:
        await engine.dispose()


async def _catch_up(databases: Databases) -> dict[str, Diff]:
    return await catch_up(
        mirror_url=databases.mirror,
        source_url=databases.source,
        scratch_template_url=databases.template,
        target_url=databases.target,
    )


def _memory(
    memory: UUID,
    *,
    content: str = "x",
    parent: UUID | None = None,
    age: int = 1,
    source: str | None = None,
) -> tuple[str, dict[str, object]]:
    return (
        INSERT_MEMORY,
        {
            "id": memory,
            "user": USER,
            "content": content,
            "parent": parent,
            "root": parent,
            "age": age,
            "source": source,
        },
    )


def _episode(
    episode: UUID, date: str, entries: Sequence[dict[str, str]]
) -> tuple[str, dict[str, object]]:
    return (
        INSERT_EPISODE,
        {"id": episode, "user": USER, "date": date, "entries": json.dumps(list(entries))},
    )


def test_the_checksum_diff_names_new_changed_and_deleted_keys_only() -> None:
    mirror: dict[tuple[object, ...], str] = {("a",): "1", ("b",): "2", ("c",): "3"}
    source: dict[tuple[object, ...], str] = {("a",): "1", ("b",): "9", ("d",): "4"}

    assert diff(source, mirror) == Diff(
        changed=frozenset({("b",), ("d",)}), deleted=frozenset({("c",)})
    )


async def test_the_catch_up_moves_only_the_rows_that_changed(databases: Databases) -> None:
    kept, changed, gone, new = uuid4(), uuid4(), uuid4(), uuid4()
    await _precopy(databases, _memory(kept), _memory(changed), _memory(gone))
    await _run(
        databases.source,
        ("UPDATE memories SET content = 'edited' WHERE id = %(id)s", {"id": changed}),
        ("DELETE FROM memories WHERE id = %(id)s", {"id": gone}),
        _memory(new),
    )
    untouched = "SELECT xmin::text FROM memories WHERE id = %(id)s"
    before = await _rows(databases.target, untouched, {"id": kept})

    report = await _catch_up(databases)

    assert report["memories"] == Diff(
        changed=frozenset({(changed,), (new,)}), deleted=frozenset({(gone,)})
    )
    assert await _rows(databases.target, untouched, {"id": kept}) == before
    assert set(await _rows(databases.target, "SELECT id, content FROM memories")) == {
        (kept, "x"),
        (changed, "edited"),
        (new, "x"),
    }


async def test_checkpoint_rows_are_copied_as_they_are(databases: Databases) -> None:
    rows: list[tuple[str, dict[str, object]]] = [
        (INSERT_CHECKPOINT, {"thread": "t1", "id": "c1", "body": Jsonb({"v": 1})}),
        (INSERT_CHECKPOINT, {"thread": "t1", "id": "c2", "body": Jsonb({"v": 2})}),
    ]
    await _precopy(databases, *rows)
    await _run(
        databases.source,
        (
            "UPDATE checkpoints SET checkpoint = %(body)s WHERE checkpoint_id = 'c1'",
            {"body": Jsonb({"v": 9})},
        ),
        ("DELETE FROM checkpoints WHERE checkpoint_id = 'c2'", {}),
        (INSERT_CHECKPOINT, {"thread": "t2", "id": "c3", "body": Jsonb({"v": 3})}),
    )

    await _catch_up(databases)

    every_row = "SELECT md5(c::text) FROM checkpoints AS c ORDER BY 1"
    assert await _rows(databases.target, every_row) == await _rows(databases.source, every_row)
    assert len(await _rows(databases.target, every_row)) == 2


async def test_a_converted_row_arrives_in_the_target_shape(databases: Databases) -> None:
    memory, entity, episode, new_episode = uuid4(), uuid4(), uuid4(), uuid4()
    await _precopy(
        databases,
        _memory(memory),
        (
            "INSERT INTO memory_entities VALUES (%(id)s, %(user)s, 'Ada', 'ada', 'person', '2026-12-01T00:00:00Z'::timestamptz)",
            {"id": entity, "user": USER},
        ),
        _episode(episode, "2026-12-01", [{"time": "09:00", "text": "first", "source": "chat"}]),
    )
    added = uuid4()
    await _run(
        databases.source,
        # An email's key, which names no conversation: the full run's settle clears it.
        _memory(added, source="email:abc"),
        # Names a memory and an entity the catch-up does not move: the scratch needs them.
        (
            "INSERT INTO memory_entity_links VALUES (%(memory)s, %(entity)s)",
            {"memory": memory, "entity": entity},
        ),
        (
            "UPDATE memory_episodes SET entries = entries || %(line)s::jsonb WHERE id = %(id)s",
            {"id": episode, "line": json.dumps([{"time": "10:00", "text": "second"}])},
        ),
        _episode(new_episode, "2026-12-02", [{"time": "08:00", "text": "new", "source": "voice"}]),
    )

    await _catch_up(databases)

    assert await _rows(
        databases.target,
        "SELECT source_conversation_id, category_path, search_tsv IS NOT NULL"
        " FROM memories WHERE id = %(id)s",
        {"id": added},
    ) == [(None, "work/projects", True)]
    assert await _rows(
        databases.target, "SELECT memory_id, entity_id FROM memory_entity_links"
    ) == [(memory, entity)]
    entries = await _rows(
        databases.target,
        "SELECT episode_id, array_agg(ARRAY[time, text, source] ORDER BY id)"
        " FROM memory_episode_entries GROUP BY episode_id",
    )
    assert {row[0]: row[1] for row in entries} == {
        episode: [["09:00", "first", "chat"], ["10:00", "second", ""]],
        new_episode: [["08:00", "new", "voice"]],
    }


async def test_a_deleted_row_goes_with_what_its_foreign_keys_say(databases: Databases) -> None:
    parent, child, episode = uuid4(), uuid4(), uuid4()
    await _precopy(
        databases,
        _memory(parent, age=2),
        _memory(child, parent=parent),
        _episode(episode, "2026-12-01", [{"time": "09:00", "text": "a", "source": "chat"}]),
    )
    await _run(
        databases.source,
        ("DELETE FROM memories WHERE id = %(id)s", {"id": parent}),
        ("DELETE FROM memory_episodes WHERE id = %(id)s", {"id": episode}),
    )

    await _catch_up(databases)

    assert await _rows(databases.target, "SELECT id, parent_id, root_id FROM memories") == [
        (child, None, None)
    ]
    assert await _rows(databases.target, "SELECT count(*) FROM memory_episode_entries") == [(0,)]


async def test_a_memory_forked_in_the_window_is_unforked(databases: Databases) -> None:
    parent, first, second = uuid4(), uuid4(), uuid4()
    await _precopy(databases, _memory(parent, age=3), _memory(first, parent=parent, age=2))
    await _run(databases.source, _memory(second, parent=parent, age=1))

    await _catch_up(databases)

    assert set(await _rows(databases.target, "SELECT id, parent_id, root_id FROM memories")) == {
        (parent, None, None),
        (first, parent, parent),
        (second, None, parent),
    }
    assert await _rows(
        databases.target, "SELECT 1 FROM pg_indexes WHERE indexname = 'uq_memories_parent'"
    ) == [(1,)]
