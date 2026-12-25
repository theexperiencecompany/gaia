"""No test that runs on real stores can share one with another worker.

tests/helpers.py and tests/_harness hand out this worker's own Postgres, Redis and channels. A test
that dials the lane's stores instead passes alone and fails beside another worker.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
#: The tiers that run on real stores.
TIERS = ("contracts", "e2e", "integration", "stress")
#: What a tier may not do, by the call or environment variable it takes, and what it does instead.
SHARED_STORES = {
    "DATABASE_URL": "ask for pg_engine, postgres_url or checkpointer_manager",
    "POSTGRES_URL": "ask for pg_engine, postgres_url or checkpointer_manager",
    "REDIS_URL": "ask for real_redis or redis_url",
    "Redis.from_url": "build it with tests._harness.worker_redis.worker_redis",
    "AsyncPostgresSaver": "ask for pg_checkpointer: its tables are migrated once, before any test",
}


def _taken(node: ast.expr) -> str | None:
    """Return the environment variable node reads, or the store client it builds."""
    match node:
        case ast.Subscript(
            value=ast.Attribute(attr="environ"), slice=ast.Constant(value=str(name))
        ):
            return name if isinstance(node.ctx, ast.Load) else None
        case ast.Call(
            func=ast.Attribute(value=ast.Attribute(attr="environ") | ast.Name(id="os")),
            args=[ast.Constant(value=str(name)), *_],
        ):
            return name
        case ast.Call(func=ast.Name(id=name)):
            return name
        case ast.Call(func=ast.Attribute(value=ast.Name(id=owner), attr=method)):
            return f"{owner}.{method}"
        case _:
            return None


def shared_stores(source: str) -> Iterator[tuple[int, str]]:
    """Yield the line and the fix of every place source reaches a store other workers use."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.expr) and (fix := SHARED_STORES.get(_taken(node) or "")):
            yield node.lineno, fix


def test_every_tier_takes_its_stores_from_the_harness() -> None:
    offenders = [
        f"{path.relative_to(TESTS)}:{line}: {fix}"
        for tier in TIERS
        for path in sorted((TESTS / tier).rglob("*.py"))
        for line, fix in shared_stores(path.read_text())
    ]
    assert not offenders, "\n".join(offenders)


@pytest.mark.parametrize(
    "source",
    [
        'url = os.environ["DATABASE_URL"]',
        'url = os.environ.get("REDIS_URL", "redis://localhost")',
        'url = os.getenv("POSTGRES_URL")',
        "client = Redis.from_url(url, decode_responses=True)",
        "saver = AsyncPostgresSaver(conn=pool)",
    ],
)
def test_each_way_to_reach_a_shared_store_is_caught(source: str) -> None:
    assert [line for line, _ in shared_stores(source)] == [1]


def test_giving_a_child_process_its_own_store_is_allowed() -> None:
    assert not list(shared_stores('env = {**os.environ, "DATABASE_URL": own}'))
