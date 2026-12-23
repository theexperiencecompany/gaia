"""Behaviour tests for tools/lints/check_typed_boundaries.py.

The scan is exercised directly on throwaway modules; the ratchet mechanics it
runs under are covered by test_check_plr_complexity.py through _ratchet.py.
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

from check_typed_boundaries import LOOSE_ANNOTATION, STRING_KEY_READ, scan


def _rule_lines(tmp_path: Path, source: str) -> dict[str, list[int]]:
    module = tmp_path / "apps" / "api" / "app" / "services" / "probe.py"
    module.parent.mkdir(parents=True)
    module.write_text(source)
    found = scan([module])
    return {rule: lines for (_, rule), lines in found.items()}


def test_loose_annotations_are_the_any_and_bare_dict_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from typing import Any\n"
        "def a(x: dict[str, Any]) -> None: ...\n"
        "def b(x: dict[str, int]) -> list[dict]: ...\n"
        "def c(x: Any, *args: str, **kw: dict[str, str]) -> dict[str, list[Any]]: ...\n"
        "def d(x: int) -> str: ...\n"
    )
    assert _rule_lines(tmp_path, source)[LOOSE_ANNOTATION] == [2, 3, 4, 4]


def test_string_key_reads_are_get_and_subscript_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from typing import Literal\n"
        "def f(payload, request, os):\n"
        "    a = payload.get('id')\n"
        "    b = payload['id']\n"
        "    payload['id'] = 1\n"
        "    c = request.headers['authorization']\n"
        "    d = request.query_params.get('page')\n"
        "    e = os.environ['HOME']\n"
        "    g: Literal['x'] = 'x'\n"
        "    return payload.get(a)\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [3, 4]


def test_a_models_config_is_a_typed_dict_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "def f(model, payload):\n"
        "    a = model.model_config.get('extra')\n"
        "    b = model.model_config['extra']\n"
        "    return payload.get('extra')\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [4]


def test_a_quoted_forward_reference_in_an_annotation_is_not_a_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "class Group:\n"
        "    nested: list['Group'] = []\n"
        "def f(items: dict['Group', int]) -> list['Group']:\n"
        "    return items['key']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [4]


def test_boundary_modules_are_not_scanned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    module = tmp_path / "apps" / "api" / "app" / "patches" / "vendored.py"
    module.parent.mkdir(parents=True)
    module.write_text("def f(x: dict) -> dict: return x['a']\n")
    assert scan([module]) == {}


def test_a_route_decorator_is_not_a_string_key_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = "@router.get('/todos')\nasync def list_todos(payload):\n    return payload.get('id')\n"
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [3]


def test_a_read_on_a_name_annotated_with_a_typeddict_is_not_a_guess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from typing import TypedDict\n"
        "class Probe(TypedDict):\n"
        "    ok: bool\n"
        "class DeepProbe(Probe):\n"
        "    url: str\n"
        "def f(result: Probe, deep: DeepProbe | None, call: ToolCall, raw: dict) -> None:\n"
        "    local: Probe = result\n"
        "    a = result['ok']\n"
        "    b = deep['url']\n"
        "    c = call.get('name')\n"
        "    d = local['ok']\n"
        "    e = raw['ok']\n"
        "    g = result['ok']['x'] if False else None\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [12, 13]


def test_an_alias_of_a_typeddict_union_is_a_declared_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checker key-checks a read through an alias whose every arm is a TypedDict."""
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from typing import Annotated, Any, Literal, TypedDict\n"
        "from pydantic import Field\n"
        "class Check(TypedDict):\n"
        "    type: Literal['check']\n"
        "class Secret(TypedDict):\n"
        "    type: Literal['secret']\n"
        "Question = Annotated[Check | Secret, Field(discriminator='type')]\n"
        "Either = Check | Secret | None\n"
        "Loose = Check | dict[str, Any]\n"
        "def f(q: Question, e: Either, loose: Loose) -> None:\n"
        "    a = q['type']\n"
        "    b = e['type']\n"
        "    c = loose['type']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [13]


def test_a_typeddict_binding_reaches_closures_but_not_rebindings_or_other_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from typing import TypedDict\n"
        "class Probe(TypedDict):\n"
        "    ok: bool\n"
        "def typed(payload: Probe) -> None:\n"
        "    a = payload['ok']\n"
        "    def closure():\n"
        "        return payload['ok']\n"
        "    def nested(payload):\n"
        "        return payload['ok']\n"
        "def untyped(payload):\n"
        "    return payload['ok']\n"
        "payload['ok']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [9, 11, 12]


def test_a_class_built_on_an_imported_library_typeddict_is_a_typeddict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from langgraph_bigtool.graph import State as _BigtoolState\n"
        "from langgraph.graph import MessagesState\n"
        "from elsewhere.graph import State as _Unlisted\n"
        "class State(_BigtoolState):\n"
        "    todos: list\n"
        "class Other(_Unlisted):\n"
        "    todos: list\n"
        "def f(state: State, plain: MessagesState, other: Other) -> None:\n"
        "    a = state.get('messages')\n"
        "    b = plain['messages']\n"
        "    c = other.get('messages')\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [11]


def test_a_class_built_on_a_parametrized_library_typeddict_is_a_typeddict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from langchain.agents.middleware.types import AgentState\n"
        "class GaiaState(AgentState[object], total=False):\n"
        "    ids: list\n"
        "def f(state: GaiaState, plain: dict) -> None:\n"
        "    a = state.get('ids')\n"
        "    b = plain['ids']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [6]


def test_a_loop_over_a_typeddict_collection_binds_a_typed_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from collections.abc import Iterable, Sequence\n"
        "from typing import Any, TypedDict\n"
        "class Turn(TypedDict):\n"
        "    role: str\n"
        "def f(history: list[Turn], seq: Sequence[Turn], it: Iterable[Turn], s: set[Turn],\n"
        "      fs: frozenset[Turn], tup: tuple[Turn, ...], calls: list[ToolCall],\n"
        "      raw, loose: list[dict[str, Any]]) -> None:\n"
        "    a = [turn.get('role') for turn in history]\n"
        "    for t in seq:\n"
        "        b = t['role']\n"
        "    c = {x['role'] for x in it}\n"
        "    d = {y['role']: 1 for y in s}\n"
        "    e = list(z['role'] for z in tup)\n"
        "    g = [call['name'] for call in calls]\n"
        "    h = [r['role'] for r in raw]\n"
        "    i = [w['role'] for w in loose]\n"
        "    for u in history:\n"
        "        u = u.copy()\n"
        "        j = u['role']\n"
        "    for k, v in enumerate(history):\n"
        "        m = v['role']\n"
        "    n = [q['role'] for q in fs]\n"
        "    def closure():\n"
        "        return [p['role'] for p in history]\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [15, 16, 19, 21]


def test_a_typevar_bound_to_a_typeddict_is_a_declared_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checker key-checks a read through a TypeVar against its TypedDict bound."""
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from collections.abc import Mapping\n"
        "from typing import Any, TypedDict, TypeVar\n"
        "class Doc(TypedDict):\n"
        "    id: str\n"
        "DocT = TypeVar('DocT', bound=Doc)\n"
        "LooseT = TypeVar('LooseT', bound=Mapping[str, Any])\n"
        "def f(doc: DocT, docs: list[DocT], loose: LooseT) -> None:\n"
        "    a = doc['id']\n"
        "    b = [d['id'] for d in docs]\n"
        "    c = loose['id']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [10]


def test_a_typevar_exemption_stays_in_the_module_that_binds_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another module's T of the same name is its own TypeVar, with its own bound."""
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    package = tmp_path / "apps" / "api" / "app" / "services"
    package.mkdir(parents=True)
    typed, loose = package / "typed.py", package / "loose.py"
    typed.write_text(
        "from typing import TypedDict, TypeVar\n"
        "class Doc(TypedDict):\n"
        "    id: str\n"
        "T = TypeVar('T', bound=Doc)\n"
        "def f(doc: T) -> str:\n"
        "    return doc['id']\n"
    )
    loose.write_text(
        "from collections.abc import Mapping\n"
        "from typing import TypeVar\n"
        "T = TypeVar('T', bound=Mapping[str, str])\n"
        "def g(value: T) -> str:\n"
        "    return value['id']\n"
    )
    found = scan([typed, loose])
    assert {path: lines for (path, rule), lines in found.items() if rule == STRING_KEY_READ} == {
        "apps/api/app/services/loose.py": [5]
    }


def test_a_typevar_name_bound_two_ways_in_one_module_is_never_exempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A class-scoped TypeVar shadows nothing at module level, and is no exemption either."""
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from collections.abc import Mapping\n"
        "from typing import Generic, TypedDict, TypeVar\n"
        "class Doc(TypedDict):\n"
        "    id: str\n"
        "T = TypeVar('T', bound=Mapping[str, str])\n"
        "class Box(Generic[T]):\n"
        "    T = TypeVar('T', bound=Doc)\n"
        "def f(value: T) -> str:\n"
        "    return value['id']\n"
        "U = TypeVar('U', bound=Doc)\n"
        "class Shadow:\n"
        "    U = TypeVar('U', bound=Mapping[str, str])\n"
        "def g(value: U) -> str:\n"
        "    return value['id']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [9, 14]


def test_a_loop_over_a_typeddict_mapping_binds_its_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from collections.abc import Mapping\n"
        "from typing import Any, TypedDict\n"
        "class Entry(TypedDict):\n"
        "    name: str\n"
        "def f(tools: dict[str, Entry], ro: Mapping[str, Entry], raw: dict[str, dict[str, Any]]) -> None:\n"
        "    for v in tools.values():\n"
        "        a = v['name']\n"
        "    for k, e in ro.items():\n"
        "        b = e['name']\n"
        "    c = {k2: w['name'] for k2, w in tools.items()}\n"
        "    d = [x.get('name') for x in ro.values()]\n"
        "    for r in raw.values():\n"
        "        g = r['name']\n"
        "    for key in tools.keys():\n"
        "        h = key['name']\n"
        "    for y in tools.values():\n"
        "        y = {}\n"
        "        i = y['name']\n"
        "    for m, n in tools.values():\n"
        "        j = n['name']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [13, 15, 18, 20]


def test_each_comprehension_is_its_own_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "def f(messages, made: list[ToolCall]) -> None:\n"
        "    raw = [call for m in messages for call in m.tool_calls]\n"
        "    a = [call.get('name') for call in made]\n"
        "    b = [call.get('name') for call in raw]\n"
        "    for call in raw:\n"
        "        d = call['name']\n"
        "    c = [call['name'] for call in made]\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [4, 6]


def test_an_optional_typeddict_collection_still_binds_its_loop_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from typing import Any, Optional, TypedDict\n"
        "class Turn(TypedDict):\n"
        "    role: str\n"
        "def f(history: list[Turn] | None, old: Optional[list[Turn]],\n"
        "      loose: list[dict[str, Any]] | None) -> None:\n"
        "    a = [turn.get('role') for turn in history or []]\n"
        "    b = [turn.get('role') for turn in history]\n"
        "    c = [turn['role'] for turn in old]\n"
        "    d = [w['role'] for w in loose]\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [6, 9]


def test_a_composio_execution_response_is_a_library_typeddict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from composio.core.models.tools import ToolExecutionResponse\n"
        "def f(response: ToolExecutionResponse, other: dict) -> None:\n"
        "    a = response.get('successful')\n"
        "    b = response['error']\n"
        "    c = other['error']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [5]


def test_a_dom_nodes_attributes_are_a_string_key_read_like_any_other_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "def f(node, request) -> None:\n"
        "    a = node.attributes.get('type')\n"
        "    b = node.attributes['href']\n"
        "    c = request.headers['authorization']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [2, 3]


def test_playwrights_storage_state_is_a_library_typeddict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from playwright.sync_api import StorageState, StorageStateCookie\n"
        "def f(state: StorageState, cookie: StorageStateCookie, other: dict) -> None:\n"
        "    a = state['cookies']\n"
        "    b = cookie.get('domain')\n"
        "    c = other['cookies']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [5]


def test_a_storage_state_from_anywhere_but_playwright_is_not_a_known_typeddict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    source = (
        "from elsewhere.state import StorageState\n"
        "def f(state: StorageState) -> None:\n"
        "    a = state['cookies']\n"
    )
    assert _rule_lines(tmp_path, source)[STRING_KEY_READ] == [3]


def test_a_typeddict_declared_in_the_shared_lib_is_a_declared_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("check_typed_boundaries.REPO_ROOT", tmp_path)
    shared = tmp_path / "libs" / "shared" / "py" / "wire.py"
    shared.parent.mkdir(parents=True)
    shared.write_text("from typing import TypedDict\nclass Card(TypedDict):\n    name: str\n")
    module = tmp_path / "apps" / "api" / "app" / "services" / "probe.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        "from shared.py.wire import Card\n"
        "def f(card: Card, raw: dict[str, str]) -> str:\n"
        "    a = card['name']\n"
        "    return a + raw['name']\n"
    )
    found = scan([module], shape_sources=[shared])
    assert found == {("apps/api/app/services/probe.py", STRING_KEY_READ): [4]}
