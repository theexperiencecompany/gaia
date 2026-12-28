"""Unit tests for the custom GAIA Python AST lints.

Run from the repo root:

    uv run --project apps/api pytest tools/lints/test_lints.py -q
    # or, stdlib only:
    python3 -m pytest tools/lints/test_lints.py -q

Each test writes a tiny source snippet into a temp tree whose path carries the
segment the rule filters on (``api/v1/endpoints/``, ``app/services/``, ``app/``)
and asserts on the returned violations.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parent))

from unittest.mock import MagicMock, patch

import _common
import check_plr_complexity
import comment_slop
import comms_graph_owner
import docstring_slop
import harness_hygiene
import mutation_pragmas
import no_service_classes
import pytest
import repository_boundaries
import route_contract
import run as lint_runner
import sql_boundary
import sql_reserved_words
import table_registry
import timezone_parse_display_only
import tool_dump_boundary
import wide_events_logging


def _write(base: Path, rel: str, src: str) -> Path:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(src, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# route-contract
# --------------------------------------------------------------------------- #

_ENDPOINT_DIR = "app/api/v1/endpoints"


def test_route_handler_without_log_set_is_flagged(tmp_path: Path) -> None:
    src = (
        "@router.get('/x')\n"
        "async def get_x(user):\n"
        "    result = await do_work()\n"
        "    return JSONResponse(result)\n"
    )
    path = _write(tmp_path, f"{_ENDPOINT_DIR}/x.py", src)
    violations = route_contract.check([path])
    assert len(violations) == 1
    assert violations[0].line == 2  # the `def` line (decorators are separate AST nodes)
    assert "get_x" in violations[0].detail


def test_route_handler_with_log_set_is_clean(tmp_path: Path) -> None:
    src = (
        "@router.post('/x')\n"
        "async def create_x(user):\n"
        "    log.set(user={'id': user['id']})\n"
        "    return JSONResponse(await do_work())\n"
    )
    path = _write(tmp_path, f"{_ENDPOINT_DIR}/x.py", src)
    assert route_contract.check([path]) == []


def test_route_allowlisted_handler_is_clean(tmp_path: Path) -> None:
    # health.py::health_check is in the ratchet allowlist.
    src = "@router.get('/health')\nasync def health_check():\n    return {'ok': True}\n"
    path = _write(tmp_path, f"{_ENDPOINT_DIR}/health.py", src)
    assert route_contract.check([path]) == []


def test_non_route_function_is_ignored(tmp_path: Path) -> None:
    src = "async def helper(user):\n    return await do_work()\n"
    path = _write(tmp_path, f"{_ENDPOINT_DIR}/x.py", src)
    assert route_contract.check([path]) == []


def test_route_rule_ignores_files_outside_endpoints(tmp_path: Path) -> None:
    src = "@router.get('/x')\nasync def get_x():\n    return None\n"
    path = _write(tmp_path, "app/services/x.py", src)
    assert route_contract.check([path]) == []


# --------------------------------------------------------------------------- #
# no-service-classes
# --------------------------------------------------------------------------- #

_SERVICES_DIR = "app/services"


def test_service_class_with_instance_method_is_flagged(tmp_path: Path) -> None:
    src = (
        "class TodoService:\n"
        "    def __init__(self, db):\n"
        "        self.db = db\n"
        "    async def get(self, todo_id):\n"
        "        return await self.db.find(todo_id)\n"
    )
    path = _write(tmp_path, f"{_SERVICES_DIR}/todo.py", src)
    violations = no_service_classes.check([path])
    assert len(violations) == 1
    assert "TodoService" in violations[0].detail


def test_staticmethod_only_service_is_clean(tmp_path: Path) -> None:
    src = (
        "class TodoService:\n"
        "    @staticmethod\n"
        "    async def get(todo_id):\n"
        "        return await find(todo_id)\n"
    )
    path = _write(tmp_path, f"{_SERVICES_DIR}/todo.py", src)
    assert no_service_classes.check([path]) == []


def test_service_pydantic_and_enum_bases_are_clean(tmp_path: Path) -> None:
    src = (
        "class KnowledgeService(BaseModel):\n"
        "    name: str\n"
        "    def label(self):\n"
        "        return self.name\n"
        "\n"
        "class ModeService(StrEnum):\n"
        "    A = 'a'\n"
    )
    path = _write(tmp_path, f"{_SERVICES_DIR}/models.py", src)
    assert no_service_classes.check([path]) == []


def test_service_abc_base_is_clean(tmp_path: Path) -> None:
    src = (
        "class BaseSchedulerService(ABC):\n    def run(self):\n        raise NotImplementedError\n"
    )
    path = _write(tmp_path, f"{_SERVICES_DIR}/base.py", src)
    assert no_service_classes.check([path]) == []


def test_allowlisted_service_is_clean(tmp_path: Path) -> None:
    src = "class ComposioService:\n    def __init__(self, key):\n        self.key = key\n"
    path = _write(tmp_path, f"{_SERVICES_DIR}/composio.py", src)
    assert no_service_classes.check([path]) == []


def test_service_class_with_an_injected_engine_is_flagged(tmp_path: Path) -> None:
    src = (
        "class DeviceTokenService:\n    def __init__(self, engine):\n        self.engine = engine\n"
    )
    path = _write(tmp_path, f"{_SERVICES_DIR}/device_token_service.py", src)
    violations = no_service_classes.check([path])
    assert len(violations) == 1
    assert "DeviceTokenService" in violations[0].detail


def test_non_service_named_class_is_ignored(tmp_path: Path) -> None:
    # Stateful infra not named *Service is intentionally out of scope.
    src = "class SandboxPool:\n    def __init__(self):\n        self._lock = Lock()\n"
    path = _write(tmp_path, f"{_SERVICES_DIR}/pool.py", src)
    assert no_service_classes.check([path]) == []


# --------------------------------------------------------------------------- #
# wide-events-logging
# --------------------------------------------------------------------------- #


def test_stdlib_logging_import_is_flagged(tmp_path: Path) -> None:
    path = _write(
        tmp_path, "app/services/x.py", "import logging\nlog = logging.getLogger(__name__)\n"
    )
    violations = wide_events_logging.check([path])
    assert len(violations) == 1
    assert violations[0].line == 1


def test_loguru_import_is_flagged(tmp_path: Path) -> None:
    path = _write(tmp_path, "app/services/x.py", "from loguru import logger\n")
    assert len(wide_events_logging.check([path])) == 1


def test_relative_logging_import_is_clean(tmp_path: Path) -> None:
    # `from .logging import ...` is a local module, not stdlib logging.
    path = _write(
        tmp_path, "app/api/v1/middleware/__init__.py", "from .logging import LoggingMiddleware\n"
    )
    assert wide_events_logging.check([path]) == []


def test_wide_events_import_is_clean(tmp_path: Path) -> None:
    path = _write(tmp_path, "app/services/x.py", "from shared.py.wide_events import log\n")
    assert wide_events_logging.check([path]) == []


def test_allowlisted_sentry_path_is_clean(tmp_path: Path) -> None:
    path = _write(tmp_path, "app/config/sentry.py", "from loguru import logger as _loguru\n")
    assert wide_events_logging.check([path]) == []


# --------------------------------------------------------------------------- #
# sql-boundary
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "src",
    [
        "from sqlalchemy import select\n",
        "import asyncpg\n",
        "from psycopg_pool import AsyncConnectionPool\n",
        "from app.db.postgresql import get_db_session\n",
    ],
)
def test_sql_outside_app_db_is_flagged(tmp_path: Path, src: str) -> None:
    path = _write(tmp_path, "app/services/brand_new_service.py", src)
    violations = sql_boundary.check([path])
    assert len(violations) == 1
    assert "outside app/db/" in violations[0].detail


@pytest.mark.parametrize(
    "rel",
    ["app/db/repositories/subscriptions.py", "app/scripts/one_shot.py", "app/models/device.py"],
)
def test_sql_inside_app_db_scripts_or_allowlist_is_clean(tmp_path: Path, rel: str) -> None:
    path = _write(tmp_path, rel, "from sqlalchemy import select\n")
    assert sql_boundary.check([path]) == []


def test_unit_of_work_and_startup_hooks_are_not_sql(tmp_path: Path) -> None:
    src = (
        "from app.db.unit_of_work import unit_of_work\n"
        "from app.db.postgresql import close_postgresql_db\n"
    )
    path = _write(tmp_path, "app/services/payments/subscription_events.py", src)
    assert sql_boundary.check([path]) == []


# --------------------------------------------------------------------------- #
# table-registry
# --------------------------------------------------------------------------- #

_REGISTRY_SRC = (
    "from app.db.tables import billing\n"
    "from app.models import device\n"
    "TABLE_MODULES = (billing, device)\n"
)
_TABLE_SRC = "class Row(Base):\n    __tablename__ = 'rows'\n"


@pytest.mark.parametrize("rel", ["app/db/tables/payouts.py", "app/models/payout_models.py"])
def test_table_module_missing_from_the_registry_is_flagged(tmp_path: Path, rel: str) -> None:
    _write(tmp_path, "app/db/tables/__init__.py", _REGISTRY_SRC)
    table = _write(tmp_path, rel, _TABLE_SRC)
    violations = table_registry.check([table])
    assert [(v.path, v.line) for v in violations] == [(table, 1)]
    assert "not in TABLE_MODULES" in violations[0].detail


def test_registered_table_modules_and_helpers_are_clean(tmp_path: Path) -> None:
    registry = _write(tmp_path, "app/db/tables/__init__.py", _REGISTRY_SRC)
    billing = _write(tmp_path, "app/db/tables/billing.py", _TABLE_SRC)
    device = _write(tmp_path, "app/models/device.py", "rows = Table('rows', metadata)\n")
    helpers = _write(tmp_path, "app/db/tables/columns.py", "def one_of(): ...\n")
    assert table_registry.check([registry, billing, device, helpers]) == []


def test_a_tree_without_the_registry_is_not_judged(tmp_path: Path) -> None:
    table = _write(tmp_path, "app/db/tables/payouts.py", _TABLE_SRC)
    assert table_registry.check([table]) == []


# --------------------------------------------------------------------------- #
# sql-reserved-words
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "sql",
    [
        'CheckConstraint("end > start", name="ordered")',
        'Index("ix", "id", postgresql_where=text("end IS NOT NULL"))',
        'Index("ix", "id", postgresql_where=sql_text(WINDOW_OPEN))',
        'CheckConstraint(f"end > {START}", name="ordered")',
    ],
)
def test_unquoted_reserved_word_column_in_raw_sql_is_flagged(tmp_path: Path, sql: str) -> None:
    src = (
        "from sqlalchemy import text as sql_text\n"
        "WINDOW_OPEN = 'end IS NULL'\n"
        "class Slot(Base):\n"
        "    start: Mapped[int] = mapped_column(Integer)\n"
        "    end: Mapped[int] = mapped_column(Integer)\n"
        f"    __table_args__ = ({sql},)\n"
    )
    path = _write(tmp_path, "app/db/tables/slots.py", src)
    violations = sql_reserved_words.check([path])
    assert len(violations) == 1
    assert "reserved-word column end" in violations[0].detail


def test_a_reserved_word_column_named_by_keyword_is_flagged(tmp_path: Path) -> None:
    src = (
        "class Slot(Base):\n"
        "    end_: Mapped[int] = mapped_column(Integer, name='end')\n"
        "    __table_args__ = (CheckConstraint('end > 0', name='positive'),)\n"
    )
    path = _write(tmp_path, "app/db/tables/slots.py", src)
    assert len(sql_reserved_words.check([path])) == 1


@pytest.mark.parametrize(
    "sql",
    [
        'CheckConstraint(\'"end" > start\', name="ordered")',
        'CheckConstraint(f"{_identifier(\'end\')} > start", name="ordered")',
        "CheckConstraint(\"start > 0 AND kind IN ('end', 'order')\", name=\"kinds\")",
    ],
)
def test_quoted_or_literal_reserved_words_are_clean(tmp_path: Path, sql: str) -> None:
    src = (
        "class Slot(Base):\n"
        "    start: Mapped[int] = mapped_column(Integer)\n"
        "    kind: Mapped[str] = mapped_column(Text)\n"
        "    end: Mapped[int] = mapped_column(Integer)\n"
        f"    __table_args__ = ({sql},)\n"
    )
    path = _write(tmp_path, "app/db/tables/slots.py", src)
    assert sql_reserved_words.check([path]) == []


def test_reserved_word_named_by_an_explicit_column_name_is_flagged(tmp_path: Path) -> None:
    src = (
        "class Ledger(Base):\n"
        "    ends_at: Mapped[int] = mapped_column('order', Integer)\n"
        "    __table_args__ = (CheckConstraint('order >= 0', name='order_positive'),)\n"
    )
    path = _write(tmp_path, "app/db/tables/ledger.py", src)
    assert [v.detail.split(":")[0] for v in sql_reserved_words.check([path])] == [
        "reserved-word column order is unquoted in raw SQL"
    ]


# --------------------------------------------------------------------------- #
# repository-boundaries
# --------------------------------------------------------------------------- #


def test_repository_public_method_returning_any_is_flagged(tmp_path: Path) -> None:
    src = (
        "from typing import Any\n"
        "class TodoRepository:\n"
        "    async def get(self, todo_id: str) -> Any:\n"
        "        return None\n"
    )
    path = _write(tmp_path, "app/db/repositories/todo.py", src)
    violations = repository_boundaries.check([path])
    assert len(violations) == 1
    assert "returns Any" in violations[0].detail


def test_repository_public_method_missing_annotation_is_flagged(tmp_path: Path) -> None:
    src = "class TodoRepository:\n    async def get(self, todo_id):\n        return None\n"
    path = _write(tmp_path, "app/db/repositories/todo.py", src)
    details = " ".join(v.detail for v in repository_boundaries.check([path]))
    assert "arg 'todo_id' has no type annotation" in details
    assert "has no return type annotation" in details


def test_repository_underscore_method_is_exempt(tmp_path: Path) -> None:
    src = (
        "from typing import Any\n"
        "class TodoRepository:\n"
        "    async def _find(self, filter_: Any) -> Any:\n"
        "        return []\n"
    )
    path = _write(tmp_path, "app/db/repositories/todo.py", src)
    assert repository_boundaries.check([path]) == []


def test_repository_fully_typed_method_is_clean(tmp_path: Path) -> None:
    src = (
        "class TodoRepository:\n"
        "    async def get(self, todo_id: str, *, user_id: str) -> str | None:\n"
        "        return None\n"
    )
    path = _write(tmp_path, "app/db/repositories/todo.py", src)
    assert repository_boundaries.check([path]) == []


def test_cache_helper_import_outside_layers_is_flagged(tmp_path: Path) -> None:
    src = "from app.db.redis import get_cache, set_cache\n"
    path = _write(tmp_path, "app/services/brand_new_service.py", src)
    violations = repository_boundaries.check([path])
    assert len(violations) == 1
    assert "entity-cache helpers outside the cache layers" in violations[0].detail


def test_cache_helper_import_allowlisted_is_clean(tmp_path: Path) -> None:
    # mcp_tools_service is the non-entity MCP-tools rollup cache (Decision 2).
    src = "from app.db.redis import get_cache, set_cache, delete_cache\n"
    path = _write(tmp_path, "app/services/mcp/mcp_tools_service.py", src)
    assert repository_boundaries.check([path]) == []


def test_cache_helper_import_inside_db_is_clean(tmp_path: Path) -> None:
    src = "from app.db.redis import get_cache, set_cache\n"
    path = _write(tmp_path, "app/db/repositories/base.py", src)
    assert repository_boundaries.check([path]) == []


def test_cache_helper_import_inside_decorators_is_clean(tmp_path: Path) -> None:
    src = "from app.db.redis import get_cache, set_cache, delete_cache\n"
    path = _write(tmp_path, "app/decorators/caching.py", src)
    assert repository_boundaries.check([path]) == []


def test_raw_redis_cache_client_import_is_not_flagged(tmp_path: Path) -> None:
    # redis_cache is the raw client (locks / rate-limits), not an entity-cache helper.
    src = "from app.db.redis import redis_cache\n"
    path = _write(tmp_path, "app/services/brand_new_service.py", src)
    assert repository_boundaries.check([path]) == []


# --------------------------------------------------------------------------- #
# comms-graph-owner
# --------------------------------------------------------------------------- #

_COMMS_LOOKUP = (
    "from app.constants.graphs import GraphName\n"
    "async def run(config):\n"
    "    graph = await GraphManager.get_graph(GraphName.COMMS)\n"
    "    await graph.aupdate_state(config, {})\n"
)


def _fence(paths: list[Path]) -> list[str]:
    return [f"{v.path.name}:{v.line} {v.detail}" for v in comms_graph_owner.check(paths)]


def test_new_module_naming_the_comms_graph_is_flagged(tmp_path: Path) -> None:
    path = _write(tmp_path, "app/services/new_writer.py", _COMMS_LOOKUP)
    assert _fence([path]) == [
        "new_writer.py:3 names the comms graph (GraphName.COMMS)",
        "new_writer.py:4 calls .aupdate_state() in a module that holds the comms graph",
    ]


def test_comms_graph_looked_up_by_string_is_flagged(tmp_path: Path) -> None:
    src = 'async def run():\n    return await providers.aget("comms_agent")\n'
    path = _write(tmp_path, "app/services/new_writer.py", src)
    assert _fence([path]) == ['new_writer.py:2 looks up the comms graph by name ("comms_agent")']


def test_aliased_comms_constructor_call_is_flagged(tmp_path: Path) -> None:
    src = (
        "from app.agents.core.graph_builder.build_graph import build_comms_graph as build\n"
        "async def go():\n"
        "    return await build()\n"
    )
    path = _write(tmp_path, "app/workers/tasks/new_task.py", src)
    assert _fence([path]) == ["new_task.py:3 calls build_comms_graph, which builds the comms graph"]


def test_executor_thread_code_is_not_flagged(tmp_path: Path) -> None:
    src = (
        "from app.constants.graphs import GraphName\n"
        "async def resume(config):\n"
        "    graph = await GraphManager.get_graph(GraphName.EXECUTOR)\n"
        "    await graph.aget_state(config)\n"
        "    await graph.aupdate_state(config, {})\n"
        "    async for _ in graph.astream({}, config):\n"
        "        pass\n"
    )
    path = _write(tmp_path, "app/agents/core/subagents/new_runner.py", src)
    assert _fence([path]) == []


def test_graph_builder_and_the_comms_runner_own_the_comms_graph(tmp_path: Path) -> None:
    builder = _write(tmp_path, "app/agents/core/graph_builder/build_graph.py", _COMMS_LOOKUP)
    runner = _write(tmp_path, "app/services/conversation/comms_runner.py", _COMMS_LOOKUP)
    assert _fence([builder, runner]) == []


def test_the_step_drives_the_runner_and_may_not_run_the_graph_itself(tmp_path: Path) -> None:
    step = _write(tmp_path, "app/services/conversation/step.py", _COMMS_LOOKUP)
    assert _fence([step]) == [
        "step.py:3 names the comms graph (GraphName.COMMS)",
        "step.py:4 calls .aupdate_state() in a module that holds the comms graph",
    ]


def test_comms_graph_rule_skips_tests(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, "tests/unit/test_writer.py", _COMMS_LOOKUP)
    assert lint_runner.main([str(tmp_path)]) == 0
    assert "comms-graph-owner" not in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# runner (run.py) — one rule crashing must not hide the others
# --------------------------------------------------------------------------- #


def test_rule_crash_reports_rule_and_file_and_remaining_rules_still_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report a crashed rule with its file, keep running the rest, and still exit non-zero."""
    _write(
        tmp_path,
        f"{_ENDPOINT_DIR}/x.py",
        "@router.get('/x')\n"
        "async def get_x(user):\n"
        "    result = await do_work()\n"
        "    return JSONResponse(result)\n",
    )  # route-contract violation — a rule that runs BEFORE the crash
    _write(
        tmp_path,
        "app/services/leaky.py",
        "from app.db.redis import get_cache\n",
    )  # repository-boundaries violation — a rule that runs AFTER the crash
    _write(
        tmp_path,
        "app/services/new_service.py",
        "class NewService:\n    def f(self):\n        pass\n",
    )

    parse_failure = SyntaxError("invalid syntax")
    parse_failure.filename = str(tmp_path / f"{_ENDPOINT_DIR}/x.py")
    parse_failure.lineno = 2

    import no_service_classes  # noqa: PLC0415 -- test-local import for patch target

    with patch.object(no_service_classes, "check", side_effect=parse_failure):
        code = lint_runner.main([str(tmp_path)])

    err = capsys.readouterr().err
    assert code == 1  # a crashed rule fails the run, like violations do
    assert "no-service-classes" in err  # the crashed rule is named
    assert f"{_ENDPOINT_DIR}/x.py:2" in err  # with the file and line it died on
    assert "SyntaxError: invalid syntax" in err  # an ast.parse failure, not a silent skip
    assert "route-contract" in err  # rules before the crash still ran
    assert "repository-boundaries" in err  # rules after the crash still ran
    assert "rule(s) crashed" in err  # the crash is in the failure summary


def test_a_schema_one_test_file_defines_and_another_binds_is_exempt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The rule must see every file at once: a parallel run once risked splitting the two apart."""
    for index in range(lint_runner.MIN_FILES_FOR_PARALLEL):
        _write(tmp_path, f"app/services/m{index}.py", "A = 1\n")
    for index in range(100):
        _write(tmp_path, f"tests/unit/test_{index:03}.py", "B = 1\n")
    lines = "\n".join(f"    Line {index} the model reads." for index in range(20))
    _write(
        tmp_path,
        "tests/unit/test_000.py",
        f'class ZzSchema(TypedDict):\n    """Describe the reply.\n\n{lines}\n    """\n',
    )
    _write(tmp_path, "tests/unit/test_099.py", "bound = llm.with_structured_output(ZzSchema)\n")

    assert lint_runner.main([str(tmp_path)]) == 0, capsys.readouterr().err


def test_a_run_keeps_no_test_file_parsed(tmp_path: Path) -> None:
    """Regression: every worker held the whole parsed test tree, 3.8 GB across a full run."""
    app = _write(tmp_path, "app/services/a.py", "A = 1\n")
    _write(tmp_path, "tests/unit/test_a.py", "def test_a() -> None:\n    assert True\n")

    assert lint_runner.main([str(tmp_path)]) == 0

    kept = {path for path in _common._TREES if path.is_relative_to(tmp_path)}
    assert kept == {app}


# --------------------------------------------------------------------------- #
# tool-dump-boundary
# --------------------------------------------------------------------------- #

_TOOL_DIR = "app/agents/tools"


def test_bare_model_dump_in_tool_is_flagged(tmp_path: Path) -> None:
    src = (
        "async def search(config, query):\n"
        "    docs = await list_docs()\n"
        "    return [d.model_dump() for d in docs]\n"
    )
    path = _write(tmp_path, f"{_TOOL_DIR}/reminder_tool.py", src)
    violations = tool_dump_boundary.check([path])
    assert len(violations) == 1
    assert violations[0].line == 3
    assert 'mode="json"' in violations[0].fix


def test_json_mode_model_dump_in_tool_is_clean(tmp_path: Path) -> None:
    src = (
        "async def search(config, query):\n"
        "    doc = await get_doc()\n"
        '    return doc.model_dump(mode="json")\n'
    )
    path = _write(tmp_path, f"{_TOOL_DIR}/reminder_tool.py", src)
    assert tool_dump_boundary.check([path]) == []


def test_non_json_mode_in_tool_is_flagged(tmp_path: Path) -> None:
    # An explicit but wrong mode is exactly the #917 bug with extra steps.
    src = (
        "async def search(config, query):\n"
        "    doc = await get_doc()\n"
        "    return doc.model_dump(mode='python')\n"
    )
    path = _write(tmp_path, f"{_TOOL_DIR}/reminder_tool.py", src)
    assert len(tool_dump_boundary.check([path])) == 1


def test_dynamic_mode_kwargs_in_tool_is_flagged(tmp_path: Path) -> None:
    # **kwargs could carry any mode; the boundary demands the literal.
    src = (
        "async def search(config, query, **kwargs):\n"
        "    doc = await get_doc()\n"
        "    return doc.model_dump(**kwargs)\n"
    )
    path = _write(tmp_path, f"{_TOOL_DIR}/reminder_tool.py", src)
    assert len(tool_dump_boundary.check([path])) == 1


def test_bare_model_dump_outside_tools_scope_is_clean(tmp_path: Path) -> None:
    # Service/repository dumps persist as timestamptz values — python mode is correct there.
    src = "async def create(doc):\n    return await repo.insert(doc.model_dump())\n"
    path = _write(tmp_path, "app/services/reminders/service.py", src)
    assert tool_dump_boundary.check([path]) == []


# --------------------------------------------------------------------------- #
# timezone-parse-display-only
# --------------------------------------------------------------------------- #


def test_timezone_parse_on_a_schedule_path_is_flagged(tmp_path: Path) -> None:
    src = (
        "def next_fire(cron: str, zone: str | None) -> datetime:\n"
        "    return get_next_run_time(cron, tz=Timezone.parse(zone))\n"
    )
    path = _write(tmp_path, "app/services/reminder_service.py", src)
    violations = timezone_parse_display_only.check([path])
    assert [v.line for v in violations] == [2]
    assert "parse_strict" in violations[0].fix


def test_timezone_parse_at_module_level_is_flagged(tmp_path: Path) -> None:
    path = _write(tmp_path, "app/constants/zones.py", 'HOME = Timezone.parse("Asia/Kolkata")\n')
    assert len(timezone_parse_display_only.check([path])) == 1


def test_timezone_parse_in_a_nested_non_text_function_is_flagged(tmp_path: Path) -> None:
    src = (
        "def label(zone: str) -> str:\n"
        "    def clock() -> datetime:\n"
        "        return Timezone.parse(zone).now()\n"
        "    return str(clock())\n"
    )
    path = _write(tmp_path, "app/services/label.py", src)
    assert [v.line for v in timezone_parse_display_only.check([path])] == [3]


def test_timezone_parse_in_a_function_that_renders_text_is_clean(tmp_path: Path) -> None:
    src = "def label(at: datetime, zone: str | None) -> str:\n    return Timezone.parse(zone).format(at)\n"
    path = _write(tmp_path, "app/utils/labels.py", src)
    assert timezone_parse_display_only.check([path]) == []


def test_timezone_parse_strict_is_clean(tmp_path: Path) -> None:
    src = "def zone(raw: str | None) -> Timezone:\n    return Timezone.parse_strict(raw)\n"
    path = _write(tmp_path, "app/services/zone.py", src)
    assert timezone_parse_display_only.check([path]) == []


def test_nested_helper_function_still_scoped_by_module(tmp_path: Path) -> None:
    src = "def _serialize(doc):\n    return doc.model_dump()\n"
    path = _write(tmp_path, f"{_TOOL_DIR}/helpers.py", src)
    assert len(tool_dump_boundary.check([path])) == 1


def test_allowlisted_function_at_audited_count_is_clean(tmp_path: Path) -> None:
    src = (
        "async def generate_image(prompt):\n"
        "    result = await api_generate_image(prompt)\n"
        "    return result.model_dump()\n"
    )
    path = _write(tmp_path, f"{_TOOL_DIR}/image_tool.py", src)
    with patch.object(
        tool_dump_boundary, "ALLOWLIST", {"app/agents/tools/image_tool.py::generate_image": 1}
    ):
        assert tool_dump_boundary.check([path]) == []


def test_new_bare_dump_in_allowlisted_function_is_flagged(tmp_path: Path) -> None:
    """Flag a new bare dump that pushes an allowlisted function past its audited count."""
    src = (
        "async def generate_image(prompt):\n"
        "    result = await api_generate_image(prompt)\n"
        "    emit(result.model_dump())\n"
        "    return result.model_dump()\n"
    )
    path = _write(tmp_path, f"{_TOOL_DIR}/image_tool.py", src)
    with patch.object(
        tool_dump_boundary, "ALLOWLIST", {"app/agents/tools/image_tool.py::generate_image": 1}
    ):
        violations = tool_dump_boundary.check([path])
    assert len(violations) == 1
    assert "beyond the 1 grandfathered" in violations[0].detail


# --------------------------------------------------------------------------- #
# plr-complexity-ratchet
# --------------------------------------------------------------------------- #

_EIGHT_ARGS = "a, b, c, d, e, f, g, h"
_LANGCHAIN_TOOL_IMPORT = "from langchain_core.tools import tool\n"


class _RuffLocation(TypedDict):
    row: int
    column: int


class _RuffRecord(TypedDict):
    """The slice of one ``ruff check --output-format json`` entry the ratchet reads."""

    filename: str
    code: str
    location: _RuffLocation


def _ruff_reported(records: list[_RuffRecord]) -> AbstractContextManager[MagicMock]:
    """Stand in for the pinned ruff invocation with a canned JSON result."""
    return patch(
        "check_plr_complexity.subprocess.run",
        return_value=SimpleNamespace(returncode=1, stdout=json.dumps(records), stderr=""),
    )


def _plr(path: Path, code: str, row: int) -> _RuffRecord:
    return {"filename": str(path), "code": code, "location": {"row": row, "column": 11}}


def _scan(tmp_path: Path, records: list[_RuffRecord]) -> dict[tuple[str, str], int]:
    with (
        patch.object(check_plr_complexity, "REPO_ROOT", tmp_path.resolve()),
        _ruff_reported(records),
    ):
        return check_plr_complexity._current_violations()


@pytest.mark.parametrize(
    ("binding", "decorator"),
    [
        (_LANGCHAIN_TOOL_IMPORT, "@tool"),
        (_LANGCHAIN_TOOL_IMPORT, "@tool(parse_docstring=True)"),
        ("from langchain_core.tools import tool as langchain_tool\n", "@langchain_tool"),
        ("import langchain_core.tools as lc_tools\n", "@lc_tools.tool"),
        ("import langchain_core.tools\n", "@langchain_core.tools.tool"),
    ],
)
def test_tool_decorated_function_is_exempt_from_the_argument_limit(
    tmp_path: Path, binding: str, decorator: str
) -> None:
    """Waive the argument count on a LangChain @tool, however it is imported.

    A @tool's parameters are the schema the model sees, so the argument count is
    the tool's contract rather than complexity.
    """
    src = f"{binding}{decorator}\nasync def create_thing({_EIGHT_ARGS}):\n    return a\n"
    path = _write(tmp_path, "app/agents/tools/thing_tool.py", src)

    assert _scan(tmp_path, [_plr(path, "PLR0913", 3)]) == {}


@pytest.mark.parametrize(
    ("binding", "decorator"),
    [
        ("", "@tool"),
        ("from mcp.server.fastmcp import tool\n", "@tool"),
        ("import mcp\n", "@mcp.tool"),
        ("", "@server.tool"),
    ],
)
def test_a_tool_decorator_not_bound_to_langchain_gets_no_waiver(
    tmp_path: Path, binding: str, decorator: str
) -> None:
    """Match the decorator by its import, not its spelling.

    An unimported or non-LangChain ``tool`` is an unrelated decorator, so its
    function is held to the argument limit.
    """
    src = f"{binding}{decorator}\nasync def create_thing({_EIGHT_ARGS}):\n    return a\n"
    path = _write(tmp_path, "app/agents/tools/thing_tool.py", src)
    row = src.count("\n", 0, src.index("async def")) + 1

    assert _scan(tmp_path, [_plr(path, "PLR0913", row)]) == {
        ("app/agents/tools/thing_tool.py", "PLR0913"): row
    }


def test_tool_decorated_function_is_still_held_to_the_branch_limit(tmp_path: Path) -> None:
    """Waive only the argument count on a @tool.

    Branches inside the body are ordinary complexity and must still fail, on the
    very same function.
    """
    src = f"{_LANGCHAIN_TOOL_IMPORT}@tool\nasync def create_thing({_EIGHT_ARGS}):\n    return a\n"
    path = _write(tmp_path, "app/agents/tools/thing_tool.py", src)

    violations = _scan(tmp_path, [_plr(path, "PLR0913", 3), _plr(path, "PLR0912", 3)])

    assert violations == {("app/agents/tools/thing_tool.py", "PLR0912"): 3}


def test_plain_function_with_too_many_arguments_is_still_reported(tmp_path: Path) -> None:
    src = f"async def create_thing({_EIGHT_ARGS}):\n    return a\n"
    path = _write(tmp_path, "app/services/thing_service.py", src)

    assert _scan(tmp_path, [_plr(path, "PLR0913", 1)]) == {
        ("app/services/thing_service.py", "PLR0913"): 1
    }


def test_the_waiver_is_per_function_not_per_file(tmp_path: Path) -> None:
    """An undecorated helper sharing a file with a @tool gets no cover from it."""
    src = (
        f"{_LANGCHAIN_TOOL_IMPORT}@tool\nasync def create_thing({_EIGHT_ARGS}):\n    return a\n"
        f"\n\ndef _helper({_EIGHT_ARGS}):\n    return a\n"
    )
    path = _write(tmp_path, "app/agents/tools/thing_tool.py", src)

    violations = _scan(tmp_path, [_plr(path, "PLR0913", 3), _plr(path, "PLR0913", 7)])

    assert violations == {("app/agents/tools/thing_tool.py", "PLR0913"): 7}


def test_a_differently_decorated_function_gets_no_waiver(tmp_path: Path) -> None:
    """Grant the waiver to the @tool decorator only.

    A route handler or any other decorated function is held to the argument limit.
    """
    src = f"@router.post('/x')\nasync def create_thing({_EIGHT_ARGS}):\n    return a\n"
    path = _write(tmp_path, "app/api/v1/endpoints/thing.py", src)

    assert _scan(tmp_path, [_plr(path, "PLR0913", 2)]) == {
        ("app/api/v1/endpoints/thing.py", "PLR0913"): 2
    }


# --------------------------------------------------------------------------- #
# docstring-content
# --------------------------------------------------------------------------- #


def _docstring_codes(tmp_path: Path, rel: str, src: str) -> list[str]:
    violations = docstring_slop.check([_write(tmp_path, rel, src)])
    return sorted(v.detail.split(":")[0] for v in violations)


def _same_named_bases(tmp_path: Path) -> list[Path]:
    # memory_db_models.MemoryDocument is SQLAlchemy; memory_models.MemoryDocument is Pydantic.
    return [
        _write(
            tmp_path, "app/models/memory_db_models.py", "class MemoryDocument(Base):\n    pass\n"
        ),
        _write(
            tmp_path, "app/models/memory_models.py", "class MemoryDocument(BaseModel):\n    pass\n"
        ),
    ]


def test_a_subclass_of_a_non_runtime_twin_is_still_checked(tmp_path: Path) -> None:
    row = _write(
        tmp_path,
        "app/models/rows.py",
        "from app.db.tables.memory import MemoryDocument\n\n\n"
        'class Row(MemoryDocument):\n    """Row with ``markup``."""\n',
    )
    violations = docstring_slop.check([*_same_named_bases(tmp_path), row])
    assert sorted(v.detail.split(":")[0] for v in violations) == ["DS2", "DS3"]


def test_a_subclass_of_the_runtime_twin_stays_exempt(tmp_path: Path) -> None:
    view = _write(
        tmp_path,
        "app/models/views.py",
        "from app.models.memory_models import MemoryDocument\n\n\n"
        'class View(MemoryDocument):\n    """View with ``markup``."""\n',
    )
    assert docstring_slop.check([*_same_named_bases(tmp_path), view]) == []


def test_a_base_named_through_its_module_resolves_to_that_module(tmp_path: Path) -> None:
    view = _write(
        tmp_path,
        "app/models/views.py",
        "from app.models import memory_models\n\n\n"
        'class View(memory_models.MemoryDocument):\n    """View with ``markup``."""\n',
    )
    assert docstring_slop.check([*_same_named_bases(tmp_path), view]) == []


def test_a_base_named_through_an_aliased_module_import_is_still_checked(tmp_path: Path) -> None:
    row = _write(
        tmp_path,
        "app/models/rows.py",
        "import app.db.tables.memory as db_models\n\n\n"
        'class Row(db_models.MemoryDocument):\n    """Row with ``markup``."""\n',
    )
    violations = docstring_slop.check([*_same_named_bases(tmp_path), row])
    assert sorted(v.detail.split(":")[0] for v in violations) == ["DS2", "DS3"]


def test_docstring_over_the_function_cap_is_ds1(tmp_path: Path) -> None:
    body = "\n".join(f"    line {i}." for i in range(7))
    src = f'def f():\n    """Summary.\n\n{body}\n    """\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == ["DS1"]


def test_class_and_module_caps_are_wider_than_the_function_cap(tmp_path: Path) -> None:
    body = "\n".join(f"    line {i}." for i in range(7))
    src = f'"""Module.\n\n{body}\n"""\n\nclass C:\n    """Summary.\n\n{body}\n    """\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == []


def test_backticks_and_rst_markup_are_ds2_and_ds3(tmp_path: Path) -> None:
    src = 'def f():\n    """Read ``x`` from :param y:."""\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == ["DS2", "DS3"]


def test_multi_line_test_docstring_is_ds4_only_in_test_files(tmp_path: Path) -> None:
    src = 'def test_x():\n    """Summary.\n\n    More.\n    """\n'
    assert _docstring_codes(tmp_path, "tests/unit/test_x.py", src) == ["DS4"]
    assert _docstring_codes(tmp_path, "app/x.py", src) == []


def test_test_module_docstring_is_capped_by_ds1_not_ds4(tmp_path: Path) -> None:
    # The module's name is its file stem (test_x); DS4 is about test functions.
    src = '"""Summary.\n\nThree stub seams, and why seam B must patch at each importer.\n"""\n'
    assert _docstring_codes(tmp_path, "tests/unit/test_x.py", src) == []


def test_one_line_test_docstring_is_clean(tmp_path: Path) -> None:
    src = 'def test_x():\n    """Regression for #859: a cancelled executor left a stale tool result."""\n'
    assert _docstring_codes(tmp_path, "tests/unit/test_x.py", src) == []


def test_summary_restating_the_name_is_ds5(tmp_path: Path) -> None:
    src = 'def get_user_profile(user_id):\n    """Get the user profile."""\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == ["DS5"]


def test_summary_saying_more_than_the_name_is_clean(tmp_path: Path) -> None:
    src = 'def get_user_profile(user_id):\n    """Read the profile through the per-user cache; misses hit Postgres."""\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == []


def test_args_entry_restating_its_name_and_carrying_a_type_is_ds6_and_ds7(tmp_path: Path) -> None:
    src = (
        "def f(user_id, limit):\n"
        '    """Fetch rows.\n\n'
        "    Args:\n"
        "        user_id: The user ID.\n"
        "        limit (int): Rows per page; the last page may be short.\n"
        '    """\n'
    )
    assert _docstring_codes(tmp_path, "app/x.py", src) == ["DS6", "DS7"]


def test_examples_section_is_ds8(tmp_path: Path) -> None:
    src = 'def f():\n    """Do a thing.\n\n    Examples:\n        f()\n    """\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == ["DS8"]


@pytest.mark.parametrize(
    "decorator",
    ["@tool", "@composio.tools.custom_tool(toolkit='X')", "@router.get('/x')", "@with_doc(DOC)"],
)
def test_runtime_docstrings_are_never_checked(tmp_path: Path, decorator: str) -> None:
    body = "\n".join(f"    line {i} with ``markup``." for i in range(9))
    src = f'{decorator}\ndef f():\n    """Summary.\n\n{body}\n    """\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == []


def test_bare_mock_patch_is_not_a_route_decorator(tmp_path: Path) -> None:
    # `@patch(...)` is unittest.mock; only `@router.patch(...)` is a route.
    src = '@patch("x.y")\ndef test_x(m):\n    """Summary.\n\n    More.\n    """\n'
    assert _docstring_codes(tmp_path, "tests/unit/test_x.py", src) == ["DS4"]


def test_indirect_pydantic_subclass_docstring_is_never_checked(tmp_path: Path) -> None:
    # CamelModel lives in another file; its subclasses are schema descriptions too.
    base = _write(tmp_path, "app/models/base.py", "class CamelModel(BaseModel):\n    pass\n")
    body = "\n".join(f"    line {i} with ``markup``." for i in range(14))
    model = _write(
        tmp_path,
        "app/models/x.py",
        "from app.models.base import CamelModel\n\n\n"
        f'class M(CamelModel):\n    """Summary.\n\n{body}\n    """\n',
    )
    assert docstring_slop.check([base, model]) == []


def test_an_edited_base_is_rescanned_not_read_from_the_index_cache(tmp_path: Path) -> None:
    # A repo layout, so the rule indexes (and caches) this tree's app rather than the real one.
    _write(tmp_path, "pyproject.toml", "[tool.ruff]\n")
    base = _write(
        tmp_path, "apps/api/app/models/base.py", "class CamelModel(BaseModel):\n    pass\n"
    )
    body = "\n".join(f"    line {i} with ``markup``." for i in range(14))
    model = _write(
        tmp_path,
        "apps/api/app/models/x.py",
        "from app.models.base import CamelModel\n\n\n"
        f'class M(CamelModel):\n    """Summary.\n\n{body}\n    """\n',
    )
    assert docstring_slop.check([model]) == []
    assert (tmp_path / "apps/api/.lint_cache/docstring_slop.json").is_file()

    base.write_text("class CamelModel:\n    pass\n", encoding="utf-8")
    docstring_slop._app_index.cache_clear()  # a new run: only the on-disk cache survives
    _common._TREES.clear()

    assert docstring_slop.check([model]) != [], "a stale cache entry kept the old base"


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param(lambda version: [], id="top-level-array"),
        pytest.param(lambda version: {"version": version, "files": None}, id="files-null"),
        pytest.param(
            lambda version: {"version": version, "files": {"models/x.py": {"classes": {}}}},
            id="entry-missing-keys",
        ),
        pytest.param(
            lambda version: {"version": version, "files": {"models/x.py": []}}, id="entry-not-dict"
        ),
    ],
)
def test_a_malformed_index_cache_is_rebuilt_not_a_crash(
    tmp_path: Path, malformed: Callable[[str], object]
) -> None:
    _write(tmp_path, "pyproject.toml", "[tool.ruff]\n")
    model = _write(tmp_path, "apps/api/app/models/x.py", "class M:\n    pass\n")
    cache = tmp_path / "apps/api/.lint_cache/docstring_slop.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps(malformed(docstring_slop._CACHE_VERSION)), encoding="utf-8")

    assert docstring_slop.check([model]) == []


def test_pydantic_model_docstring_is_never_checked(tmp_path: Path) -> None:
    body = "\n".join(f"    line {i}." for i in range(14))
    src = f'class M(BaseModel):\n    """Summary.\n\n{body}\n    """\n'
    assert _docstring_codes(tmp_path, "app/x.py", src) == []


def test_ten_line_test_module_docstring_is_clean(tmp_path: Path) -> None:
    # A cross-file map lives on the module, not on any one test function.
    body = "\n".join(f"line {i} of the map." for i in range(9))
    src = f'"""{body}\n"""\n\n\ndef test_x():\n    pass\n'
    assert _docstring_codes(tmp_path, "tests/unit/test_x.py", src) == []


def test_three_line_test_function_docstring_is_ds4(tmp_path: Path) -> None:
    src = 'def test_x():\n    """Summary.\n\n    More.\n    """\n'
    assert _docstring_codes(tmp_path, "tests/unit/test_x.py", src) == ["DS4"]


def test_module_docstring_is_exempt_when_the_file_reads___doc__(tmp_path: Path) -> None:
    # apps/api/app/scripts/*.py feed the module docstring to argparse as the
    # CLI's --help text; it is runtime data, not review prose.
    body = "\n".join(f"line {i} of the CLI help text." for i in range(20))
    src = (
        f'"""{body}\n"""\n\n'
        "import argparse\n\n\n"
        "def main() -> None:\n"
        "    argparse.ArgumentParser(description=__doc__)\n"
    )
    assert _docstring_codes(tmp_path, "app/scripts/x.py", src) == []


def test_module_docstring_is_still_capped_when_the_file_does_not_read___doc__(
    tmp_path: Path,
) -> None:
    body = "\n".join(f"line {i} of the CLI help text." for i in range(20))
    src = f'"""{body}\n"""\n'
    assert _docstring_codes(tmp_path, "app/scripts/x.py", src) == ["DS1"]


def test_typeddict_referenced_by_with_structured_output_is_exempt(tmp_path: Path) -> None:
    body = "\n".join(f"    line {i}." for i in range(14))
    schema = _write(
        tmp_path,
        "app/schemas/x.py",
        f'class FooSchema(TypedDict):\n    """Summary.\n\n{body}\n    """\n',
    )
    caller = _write(
        tmp_path,
        "app/services/y.py",
        "from app.schemas.x import FooSchema\n\n\n"
        "def call(llm):\n    return llm.with_structured_output(FooSchema)\n",
    )
    assert docstring_slop.check([schema, caller]) == []


def test_typeddict_referenced_by_bind_tools_is_exempt(tmp_path: Path) -> None:
    body = "\n".join(f"    line {i}." for i in range(14))
    schema = _write(
        tmp_path,
        "app/schemas/x.py",
        f'class BarSchema(TypedDict):\n    """Summary.\n\n{body}\n    """\n',
    )
    caller = _write(
        tmp_path,
        "app/services/y.py",
        "from app.schemas.x import BarSchema\n\n\n"
        "def call(llm):\n    return llm.bind_tools(BarSchema)\n",
    )
    assert docstring_slop.check([schema, caller]) == []


def test_typeddict_never_referenced_is_still_checked(tmp_path: Path) -> None:
    # The rule is precise, not a blanket TypedDict exemption: without a real
    # with_structured_output/bind_tools reference somewhere in the tree, the
    # docstring is graded normally.
    body = "\n".join(f"    line {i}." for i in range(14))
    src = f'class UnreferencedSchema(TypedDict):\n    """Summary.\n\n{body}\n    """\n'
    assert _docstring_codes(tmp_path, "app/schemas/x.py", src) == ["DS1"]


def test_with_doc_constant_assignment_is_never_a_docstring(tmp_path: Path) -> None:
    # `NAME = "..."` is an Assign, not an Expr(Constant); ast.get_docstring
    # never sees it regardless of length, decorator, or file.
    body = "\n".join(f"line {i} of tool description." for i in range(20))
    src = f'GATHER_CONTEXT_DOC = """{body}"""\n'
    assert docstring_slop.check([_write(tmp_path, "app/templates/docstrings/x.py", src)]) == []


def test_pyproject_per_file_ignore_with_d_exempts_the_whole_file(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.ruff.lint.per-file-ignores]\n"some/dir/**" = ["D"]\n',
    )
    body = "\n".join(f"    line {i} with ``markup``." for i in range(14))
    exempt = _write(tmp_path, "some/dir/x.py", f'"""Summary.\n\n{body}\n"""\n')
    checked = _write(tmp_path, "other/y.py", f'"""Summary.\n\n{body}\n"""\n')
    violations = docstring_slop.check([exempt, checked])
    assert [v for v in violations if v.path == exempt] == []
    checked_codes = {v.detail.split(":")[0] for v in violations if v.path == checked}
    assert {"DS1", "DS2"} <= checked_codes


def test_pyproject_per_file_ignore_without_d_does_not_exempt(tmp_path: Path) -> None:
    _write(
        tmp_path, "pyproject.toml", '[tool.ruff.lint.per-file-ignores]\n"some/dir/**" = ["DOC"]\n'
    )
    body = "\n".join(f"    line {i}." for i in range(14))
    src = f'"""Summary.\n\n{body}\n"""\n'
    assert _docstring_codes(tmp_path, "some/dir/x.py", src) == ["DS1"]


def test_pyproject_per_file_ignore_literal_path_exempts_that_file_only(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.ruff.lint.per-file-ignores]\n"some/dir/models.py" = ["D"]\n',
    )
    body = "\n".join(f"    line {i}." for i in range(14))
    src = f'"""Summary.\n\n{body}\n"""\n'
    exempt = _write(tmp_path, "some/dir/models.py", src)
    other = _write(tmp_path, "some/dir/other.py", src)
    violations = docstring_slop.check([exempt, other])
    assert [v for v in violations if v.path == exempt] == []
    assert [v for v in violations if v.path == other] != []


def test_pyproject_per_file_ignore_basename_pattern_matches_anywhere(tmp_path: Path) -> None:
    # A bare pattern (no "/") matches the basename anywhere in the tree --
    # ruff's documented "single-path pattern" rule.
    _write(tmp_path, "pyproject.toml", '[tool.ruff.lint.per-file-ignores]\n"models.py" = ["D"]\n')
    body = "\n".join(f"    line {i}." for i in range(14))
    exempt = _write(tmp_path, "deep/nested/models.py", f'"""Summary.\n\n{body}\n"""\n')
    assert docstring_slop.check([exempt]) == []


def test_set_repo_root_overrides_auto_detection(tmp_path: Path) -> None:
    # Auto-detection walks UP and stops at the nearest ruff-configured
    # pyproject.toml (one with no per-file-ignores, here) -- an explicit
    # override reaches the outer one instead, matched against ITS root,
    # proving the override takes precedence rather than merely filling a gap
    # auto-detection would have left empty anyway.
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.ruff.lint.per-file-ignores]\n"scan/some/dir/**" = ["D"]\n',
    )
    _write(tmp_path, "scan/pyproject.toml", "[tool.ruff]\n")
    body = "\n".join(f"    line {i}." for i in range(14))
    exempt = _write(tmp_path, "scan/some/dir/x.py", f'"""Summary.\n\n{body}\n"""\n')
    assert docstring_slop.check([exempt]) != []
    try:
        docstring_slop.set_repo_root(tmp_path)
        assert docstring_slop.check([exempt]) == []
    finally:
        docstring_slop.set_repo_root(None)


def test_runner_repo_root_flag_reaches_docstring_content(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.ruff.lint.per-file-ignores]\n"scan/some/dir/**" = ["D"]\n',
    )
    body = "\n".join(f"    line {i}." for i in range(14))
    scan_dir = tmp_path / "scan"
    _write(scan_dir, "some/dir/x.py", f'"""Summary.\n\n{body}\n"""\n')
    try:
        assert lint_runner.main(["--repo-root", str(tmp_path), str(scan_dir)]) == 0
    finally:
        docstring_slop.set_repo_root(None)


# --------------------------------------------------------------------------- #
# comment-content
# --------------------------------------------------------------------------- #


def _comment_codes(tmp_path: Path, src: str) -> list[str]:
    violations = comment_slop.check([_write(tmp_path, "app/x.py", src)])
    return sorted(v.detail.split(":")[0] for v in violations)


def test_four_consecutive_comment_lines_are_cm1_once(tmp_path: Path) -> None:
    src = "# one\n# two\n# three\n# four\n# five\nX = 1\n"
    violations = comment_slop.check([_write(tmp_path, "app/x.py", src)])
    assert [(v.line, v.detail[:3]) for v in violations] == [(1, "CM1")]


def test_three_consecutive_comment_lines_are_clean(tmp_path: Path) -> None:
    assert _comment_codes(tmp_path, "# one\n# two\n# three\nX = 1\n") == []


def test_pragmas_and_trailing_comments_do_not_count(tmp_path: Path) -> None:
    src = "# noqa: E501\n# ty: ignore\n# fmt: off\n# pragma: no cover\nX = 1  # why\nY = 2  # why\n"
    assert _comment_codes(tmp_path, src) == []


def test_banner_inside_a_function_is_cm2(tmp_path: Path) -> None:
    src = "def f():\n    # ---- Step 1 ----\n    a = 1\n    # Step 2: go\n    return a\n"
    assert _comment_codes(tmp_path, src) == ["CM2", "CM2"]


def test_module_and_class_level_banners_are_allowed(tmp_path: Path) -> None:
    src = "# ---- Redis keys ----\nX = 1\n\nclass Settings:\n    # ---- Bot config ----\n    y: int = 2\n"
    assert _comment_codes(tmp_path, src) == []


def test_comment_restating_the_next_line_is_cm3(tmp_path: Path) -> None:
    src = "def f(rows):\n    # sort by date\n    rows.sort(key=by_date)\n"
    assert _comment_codes(tmp_path, src) == ["CM3"]


def test_comment_saying_why_is_clean(tmp_path: Path) -> None:
    src = "def f(rows):\n    # stable sort keeps same-day rows in insertion order\n    rows.sort(key=by_date)\n"
    assert _comment_codes(tmp_path, src) == []


def test_runner_hands_test_files_only_to_rules_that_opt_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        tmp_path, "tests/unit/test_x.py", 'def test_x():\n    """Summary.\n\n    More.\n    """\n'
    )
    _write(
        tmp_path,
        "tests/unit/test_y.py",
        "from app.db.redis import get_cache\n",
    )
    code = lint_runner.main([str(tmp_path)])
    err = capsys.readouterr().err
    assert code == 1
    assert "DS4" in err  # docstring-content opted in and saw the test file
    assert "repository-boundaries" not in err  # the boundary rule still skips tests


# --------------------------------------------------------------------------- #
# mutation-pragmas
# --------------------------------------------------------------------------- #


def _pragma_lines(tmp_path: Path, src: str) -> list[int]:
    path = _write(tmp_path, "app/x.py", src)
    return [v.line for v in mutation_pragmas.check([path])]


def test_a_pragma_mutmut_honours_is_clean(tmp_path: Path) -> None:
    src = (
        "def f(a):\n"
        "    x = [\n"
        "        {'$limit': 1},  # pragma: no mutate\n"
        "    ]\n"
        "    # pragma: no mutate start\n"
        "    y = g(a, 1)\n"
        "    # pragma: no mutate end\n"
        "    z = h(  # pragma: no mutate\n"
        "        a,\n"
        "    )\n"
        "    return g(\n"
        "        a\n"
        "    )  # pragma: no mutate\n"
    )
    assert _pragma_lines(tmp_path, src) == []


def test_a_start_or_end_inside_brackets_is_flagged(tmp_path: Path) -> None:
    src = (
        "x = [\n    # pragma: no mutate start\n    {'$limit': 1},\n    # pragma: no mutate end\n]\n"
    )
    assert _pragma_lines(tmp_path, src) == [2, 4]


def test_an_end_with_no_open_start_is_flagged(tmp_path: Path) -> None:
    src = "def f(a):\n    y = g(a, 1)\n    # pragma: no mutate end\n    return y\n"
    assert _pragma_lines(tmp_path, src) == [3]


def test_a_start_never_ended_is_flagged(tmp_path: Path) -> None:
    src = "def f(a):\n    # pragma: no mutate start\n    return g(a, 1)\n"
    assert _pragma_lines(tmp_path, src) == [2]


def test_a_bare_comment_only_pragma_is_flagged(tmp_path: Path) -> None:
    src = "# pragma: no mutate -- the next line is a no-op\nx = g('a')\n"
    assert _pragma_lines(tmp_path, src) == [1]


def test_a_pragma_on_a_closing_bracket_inside_an_expression_is_flagged(tmp_path: Path) -> None:
    src = "x = [\n    {\n        'a': 1\n    },  # pragma: no mutate\n]\n"
    assert _pragma_lines(tmp_path, src) == [4]


def test_a_pragma_on_a_plain_argument_of_a_multiline_call_is_flagged(tmp_path: Path) -> None:
    src = "x = g(\n    a,  # pragma: no mutate\n    f(a),  # pragma: no mutate\n)\n"
    assert _pragma_lines(tmp_path, src) == [2]


def test_a_pragma_on_any_keyword_argument_of_a_multiline_call_is_flagged(tmp_path: Path) -> None:
    # mutmut's kw=None and drop mutants are Call-node mutants, positioned on the call's line.
    src = (
        "x = g(\n"
        "    limit=limit,  # pragma: no mutate\n"
        "    why=f'host {h}',  # pragma: no mutate\n"
        "    kind=item.kind[key],  # pragma: no mutate\n"
        "    b='s',  # pragma: no mutate -- the literal's own mutants are on this line\n"
        "    error_type=type(e).__name__,  # pragma: no mutate\n"
        "    ok=a == b,  # pragma: no mutate\n"
        ")\n"
        "y = g(c=1)  # pragma: no mutate\n"
        "z = g(  # pragma: no mutate -- the call's line skips its argument mutants\n"
        "    mode='json',  # pragma: no mutate -- and this one the literal's\n"
        ")\n"
        "# pragma: no mutate start\n"
        "w = g(\n"
        "    mode='json',  # pragma: no mutate\n"
        ")\n"
        "# pragma: no mutate end\n"
    )
    assert _pragma_lines(tmp_path, src) == [2, 3, 4]


def test_pragmas_outside_app_are_ignored(tmp_path: Path) -> None:
    path = _write(tmp_path, "scripts/x.py", "x = [\n    # pragma: no mutate start\n    1,\n]\n")
    assert mutation_pragmas.check([path]) == []


# --------------------------------------------------------------------------- #
# harness-hygiene
# --------------------------------------------------------------------------- #


def test_harness_hygiene_flags_shared_with_config_in_init_and_module(tmp_path: Path) -> None:
    src = (
        "SHARED = model.with_config(cfg)\n"
        "class MW:\n"
        "    def __init__(self, m):\n"
        "        self.m = m.with_config(cfg)\n"
        "    def run(self, m):\n"
        "        return m.with_config(configurable={})\n"
    )
    path = _write(tmp_path, "app/agents/middleware/x.py", src)
    violations = harness_hygiene.check([path])
    assert [v.line for v in violations] == [1, 4]


def test_harness_hygiene_allows_runnable_binding_in_init(tmp_path: Path) -> None:
    src = (
        "class MW:\n"
        "    def __init__(self, m):\n"
        "        self.m = RunnableBinding(bound=m, config=cfg)\n"
    )
    path = _write(tmp_path, "app/agents/middleware/x.py", src)
    assert harness_hygiene.check([path]) == []


def test_harness_hygiene_flags_http2_true(tmp_path: Path) -> None:
    src = "client = httpx.AsyncClient(http2=True)\n"
    path = _write(tmp_path, "app/agents/llm/client.py", src)
    violations = harness_hygiene.check([path])
    assert len(violations) == 1
    assert "http2=True" in violations[0].detail


def test_harness_hygiene_enforces_sandbox_and_readonly_hil_policy(tmp_path: Path) -> None:
    good_tree = tmp_path / "good"
    good_sandbox = _write(
        good_tree,
        "app/api/v1/endpoints/sandbox_execute.py",
        "s = ToolSpace(effect=claims.effect, exposure=Exposure.INTERNAL, enforce_hil_policy=True)\n",
    )
    good_ro = _write(
        good_tree,
        "app/agents/tools/execute/read_script_tool.py",
        "s = ToolSpace(effect=AllowedEffect.READ_ONLY, enforce_hil_policy=True)\n",
    )
    bad_tree = tmp_path / "bad"
    bad_sb = _write(
        bad_tree,
        "app/api/v1/endpoints/sandbox_execute.py",
        "s = ToolSpace(effect=claims.effect, exposure=Exposure.INTERNAL)\n",
    )
    bad_ro = _write(
        bad_tree,
        "app/agents/tools/execute/batch_read_tool.py",
        "s = ToolSpace(effect=AllowedEffect.READ_WRITE)\n",
    )
    assert len(harness_hygiene.check([bad_sb])) == 1
    assert len(harness_hygiene.check([bad_ro])) == 2
    assert harness_hygiene.check([good_sandbox, good_ro]) == []


def test_harness_hygiene_flags_hotpath_gemini_embeddings(tmp_path: Path) -> None:
    bad = _write(
        tmp_path,
        "app/agents/tools/retriever.py",
        "from app.constants.catalog import GEMINI_EMBEDDING_MODEL\nM = 'models/gemini-embedding-001'\n",
    )
    allowed_const = _write(
        tmp_path,
        "app/constants/catalog.py",
        "GEMINI_EMBEDDING_MODEL = 'models/gemini-embedding-001'\n",
    )
    assert len(harness_hygiene.check([bad])) == 2
    assert harness_hygiene.check([allowed_const]) == []
