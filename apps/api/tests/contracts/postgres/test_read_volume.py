"""Hot and scheduled reads stay cheap when the tables are full of rows they do not want."""

from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.read_volume import pages_read, seed

from app.constants.memory import HOSTED_EMBEDDING_MODEL
from app.db.repositories.files import file_repository
from app.db.repositories.todos import todo_repository
from app.db.vector import memory_chats, memory_vectors
from app.db.vector.memory_fill import EPISODES, MEMORIES, episode_source, memory_source
from shared.py.ids import new_object_id

MODEL = HOSTED_EMBEDDING_MODEL.name
ROWS = 6000

# A third of the rows are ones no vector is owed to, as in production: they make the planner expect
# a page of gaps at once, and so walk the table in id order to find one.
_MEMORIES = """
INSERT INTO memories (id, user_id, kind, content, category_path, source_type, mentioned_at,
                      version, is_latest, is_forgotten, importance)
SELECT gen_random_uuid(), :user, 'fact', repeat('likes tea ', 40), 'food', 'conversation', now(),
       1, n % 3 <> 0, false, 0.5
FROM generate_series(1, :rows) n
"""
_MEMORY_VECTORS = """
INSERT INTO memory_embeddings (memory_id, model, user_id, embedding)
SELECT id, :model, user_id, array_fill(0.1::real, ARRAY[CAST(:dims AS integer)])::vector FROM memories WHERE is_latest
"""
_EPISODES = """
INSERT INTO memory_episodes (id, user_id, date, summary)
SELECT gen_random_uuid(), :user, date '1990-01-01' + n, CASE WHEN n % 3 <> 0 THEN repeat('ran 10k ', 40) END
FROM generate_series(1, :rows) n
"""
_EPISODE_VECTORS = """
INSERT INTO memory_episode_embeddings (episode_id, model, user_id, embedding)
SELECT id, :model, user_id, '[0.1]'::vector FROM memory_episodes WHERE summary IS NOT NULL
"""
_TODOS = """
INSERT INTO todos (id, user_id, title)
SELECT left(md5(n::text), 24), :user, repeat('buy milk ', 40) FROM generate_series(1, :rows) n
"""
_TODO_VECTORS = """
INSERT INTO todo_embeddings (todo_id, model, user_id, embedding)
SELECT id, :model, user_id, '[0.1]'::vector FROM todos
"""
_FILES = """
INSERT INTO files (user_id, file_id, filename, type, size, url, description)
SELECT :user, gen_random_uuid()::text, 'a.pdf', 'application/pdf', 1,
       'https://files.example/' || n, CASE WHEN n % 3 <> 0 THEN repeat('notes ', 60) END
FROM generate_series(1, :rows) n
"""
_FILE_VECTORS = """
INSERT INTO document_embeddings (id, model, user_id, file_id, embedding)
SELECT file_id, :model, user_id, file_id, '[0.1]'::vector FROM files WHERE description IS NOT NULL
"""
_CHATS = """
INSERT INTO conversations (conversation_id, user_id, source, log_head)
SELECT gen_random_uuid()::text, :user, 'web', 5 FROM generate_series(1, :rows)
"""
_INDEXED = """
INSERT INTO memory_chats (conversation_id, user_id, model, indexed_through)
SELECT conversation_id, user_id, :model, 5 FROM conversations
"""


async def test_the_hourly_memory_gap_check_does_not_fetch_a_page_per_memory(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    """Production read 30,000 pages an hour, in id order, to find nothing missing."""
    user = await make_user(new_object_id())
    await seed(
        pg_engine,
        _MEMORIES,
        _MEMORY_VECTORS,
        user=user,
        rows=ROWS,
        model=MODEL,
        dims=HOSTED_EMBEDDING_MODEL.dims,
    )
    # The short vectors sit in the row, so they are pages this check must not read either.
    while await memory_vectors.fill_short_vectors(batch=ROWS):
        pass
    await seed(pg_engine)
    source = memory_source(MODEL, None, only_missing=True)

    async def walk() -> None:
        assert [page async for page in source.pages] == []

    assert source.name == MEMORIES
    assert await pages_read(pg_engine, walk) < ROWS / 4


async def test_the_hourly_episode_gap_check_does_not_fetch_a_page_per_day(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user = await make_user(new_object_id())
    await seed(pg_engine, _EPISODES, _EPISODE_VECTORS, user=user, rows=ROWS, model=MODEL)
    source = episode_source(MODEL, None, only_missing=True)

    async def walk() -> None:
        assert [page async for page in source.pages] == []

    assert source.name == EPISODES
    assert await pages_read(pg_engine, walk) < ROWS / 4


async def test_the_hourly_chat_gap_check_does_not_fetch_a_page_per_chat(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user = await make_user(new_object_id())
    await seed(pg_engine, _CHATS, _INDEXED, user=user, rows=ROWS, model=MODEL)

    async def walk() -> None:
        assert await memory_chats.unindexed_chats(MODEL, after="", limit=200) == []

    assert await pages_read(pg_engine, walk) < ROWS / 4


async def test_the_hourly_todo_gap_check_does_not_fetch_a_page_per_todo(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user = await make_user(new_object_id())
    await seed(pg_engine, _TODOS, _TODO_VECTORS, user=user, rows=ROWS, model=MODEL)

    async def walk() -> None:
        assert (
            await todo_repository.page_lacking_vectors(None, limit=200, user_id=None, model=MODEL)
            == []
        )

    assert await pages_read(pg_engine, walk) < ROWS / 4


async def test_the_hourly_file_gap_check_does_not_fetch_a_page_per_file(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user = await make_user(new_object_id())
    await seed(pg_engine, _FILES, _FILE_VECTORS, user=user, rows=ROWS, model=MODEL)

    async def walk() -> None:
        assert (
            await file_repository.page_lacking_vectors(None, limit=200, user_id=None, model=MODEL)
            == []
        )

    assert await pages_read(pg_engine, walk) < ROWS / 4


_RANDOM_VECTORS = """
INSERT INTO memory_embeddings (memory_id, model, user_id, embedding)
SELECT id, :model, user_id,
       (SELECT array_agg(random() - 0.5 + 0 * (n + length(m.content)))::vector
        FROM generate_series(1, CAST(:dims AS integer)) n)
FROM memories m WHERE is_latest
"""


async def test_a_memory_search_does_not_fetch_every_full_vector_the_user_has(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    """The largest user's search read 45,700 pages: a full vector is stored out of line, 3-4 pages each."""
    user = await make_user(new_object_id())
    rows = 3000
    await seed(
        pg_engine,
        "SELECT setseed(0.5)",
        _MEMORIES,
        _RANDOM_VECTORS,
        user=user,
        rows=rows,
        model=MODEL,
        dims=HOSTED_EMBEDDING_MODEL.dims,
    )
    while await memory_vectors.fill_short_vectors(batch=500):
        pass
    await seed(pg_engine)
    query = [1.0 if n % 2 else -1.0 for n in range(HOSTED_EMBEDDING_MODEL.dims)]

    async def search() -> None:
        assert len(await memory_vectors.nearest_memories(user, MODEL, query, 30)) == 30

    assert await pages_read(pg_engine, search) < rows
