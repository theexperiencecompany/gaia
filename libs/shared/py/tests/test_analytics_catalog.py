"""The event catalog's contract: names, owners, property kinds, emitters and the generated types."""

import ast
from datetime import timedelta
from functools import cache
import json
from pathlib import Path
import re
from typing import ClassVar
import unicodedata

from pydantic import TypeAdapter, ValidationError, create_model
import pytest
from typing_extensions import TypeForm

from shared.py.analytics.catalog import CATALOG
from shared.py.analytics.catalog.agents import AiLlmCallCompleted
from shared.py.analytics.catalog.auth import UserActive
from shared.py.analytics.catalog.base import (
    EVENT_NAME_PATTERN,
    CatalogError,
    ServerEvent,
    Surface,
    WebEvent,
)
from shared.py.analytics.catalog.billing import RateLimitHit
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.analytics.catalog.properties import (
    CurrencyCode,
    Emoji,
    Identifier,
    ModelId,
    ObjectIdStr,
    UrlPath,
)
from shared.py.analytics.codegen import (
    CATALOG_JSON,
    EVENTS_TS,
    export_catalog,
    render_typescript,
)

REPO_ROOT = Path(__file__).resolve().parents[4]

# Where each owner's emitters live, and how a call site names the event there.
_SERVER_SOURCES = ("apps/api/app",)
_VOICE_SOURCES = ("apps/voice-agent/src",)
_WEB_SOURCES = (
    "apps/web/src",
    "apps/web/instrumentation-client.ts",
    "libs/shared/ts/src/cards",
)
_BOT_SOURCES = ("libs/shared/ts/src/bots", "apps/bots")
_ATTRIBUTED_OWNERS = (Surface.SERVER, Surface.VOICE)
_TEST_PATH = re.compile(r"(__tests__|/tests?/|\.test\.tsx?$|\.spec\.tsx?$)")
_EMITTER_SITE_SOURCES = (*_SERVER_SOURCES, *_VOICE_SOURCES, "libs/shared/py")
# The capture machinery names events to configure them (the active-use set) and emits none itself.
_ANALYTICS_PACKAGE = "libs/shared/py/analytics/"
_CATALOG_MODULE = "shared.py.analytics.catalog"

# Events built in several functions, one per mutually exclusive path; a count may only fall.
_MULTI_SITE_EVENTS: dict[str, tuple[int, str]] = {
    "agent:run_started": (2, "the comms run and the executor run are different runs"),
    "approval:decided": (2, "the single and the batch decision routes; props say which"),
    "calendar:event_created": (2, "the single and the batch route; batch props say which"),
    "calendar:event_deleted": (2, "the single and the batch route; batch props say which"),
    "calendar:event_updated": (2, "the single and the batch route; batch props say which"),
    "chat:conversation_created": (2, "a user's conversation and a system one, never both"),
    "chat:conversation_deleted": (2, "delete one and delete all; props say which"),
    "chat:message_submitted": (
        3,
        "a web send, a web retry and a bot message; each accepts its own",
    ),
    "email:sent": (2, "send a new email and send a saved draft"),
    "hil:decision_submitted": (
        2,
        "auto mode's verdict has no card; a card's decision has no verdict",
    ),
    "hil:resumed": (2, "a parked todo run and a parked workflow run"),
    "integration:connect_initiated": (3, "the connect route, a connect link, a platform connect"),
    # growth approved by aryanranderiya on 2026-11-29: a connector's verify call is a new connect transport
    "integration:connected": (
        8,
        "each connect transport finishes in its own place: Composio and MCP OAuth callbacks, "
        "direct, custom, marketplace and workspace adds, bot platform links, and a connector's "
        "verify call (its key or its CLI sign-in)",
    ),
    "integration:disconnected": (
        4,
        "agent tool, settings route, workspace removal, platform unlink",
    ),
    "profile:updated": (4, "the full profile, name, timezone and card colour routes"),
    "settings:preferences_changed": (5, "one site per setting; setting says which"),
    "skill:installed": (2, "install from GitHub and write inline"),
    "todos:deleted": (2, "delete one and bulk delete; props say which"),
    "todos:toggled": (3, "a todo, a bulk selection, a subtask"),
    "todos:updated": (4, "a todo, a bulk edit, a bulk move, a subtask change"),
    "tool:used": (
        3,
        "bound tools, the execute proxy, the MCP app proxy; via and source split them",
    ),
    "workflow:created": (4, "one per origin: user, chat agent, todo conversion, todo request"),
    "workflow:executed": (2, "manual runs at the run-now route, every other trigger in the worker"),
}


def _source_texts(roots: tuple[str, ...], suffixes: tuple[str, ...]) -> list[tuple[str, str]]:
    texts: list[tuple[str, str]] = []
    for root in roots:
        base = REPO_ROOT / root
        files = [base] if base.is_file() else base.rglob("*")
        for path in files:
            relative = path.relative_to(REPO_ROOT).as_posix()
            if (
                path.suffix in suffixes
                and "node_modules" not in path.parts
                and not _TEST_PATH.search(relative)
            ):
                texts.append((relative, path.read_text(encoding="utf-8")))
    return texts


def _source_files(roots: tuple[str, ...], suffixes: tuple[str, ...]) -> list[str]:
    return [text for _, text in _source_texts(roots, suffixes)]


def _uncounted(node: ast.AST) -> list[ast.expr]:
    """Return the parts of one node that name a class without building it."""
    parts: list[ast.expr | None] = []
    if isinstance(node, ast.arg | ast.AnnAssign):
        parts.append(node.annotation)
    if isinstance(node, ast.AnnAssign) and ast.unparse(node.annotation).endswith("TypeAlias"):
        parts.append(node.value)
    elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        parts.append(node.returns)
    elif isinstance(node, ast.TypeAlias) or (
        isinstance(node, ast.Attribute) and node.attr in ("event", "__name__")
    ):
        parts.append(node.value)
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ("isinstance", "issubclass")
        and len(node.args) == 2
    ):
        parts.append(node.args[1])
    return [part for part in parts if part is not None]


def _not_emitting(tree: ast.Module) -> set[int]:
    """Ids of nodes that name a class without building it: annotations, type aliases, type checks, X.event."""
    return {
        id(child)
        for node in ast.walk(tree)
        for part in _uncounted(node)
        for child in ast.walk(part)
    }


_EVENT_CLASS_NAMES = frozenset(model.__name__ for model in CATALOG.values())
_CLASS_NAME = re.compile(r"\b[A-Z]\w+")


@cache
def _event_sources(roots: tuple[str, ...]) -> list[tuple[str, str]]:
    """Return the Python files that spell an event class at all; parsing the other 1,700 took 40 s."""
    return [
        (relative, text)
        for relative, text in _source_texts(roots, (".py",))
        # NFKC as the parser does it: a full-width spelling is the same identifier.
        if not _EVENT_CLASS_NAMES.isdisjoint(
            _CLASS_NAME.findall(unicodedata.normalize("NFKC", text))
        )
    ]


@cache
def _python_references(source: str) -> dict[str, set[str]]:
    """Each name the module's code loads, with the functions that load it; module level is ""."""
    tree = ast.parse(source)
    skipped = _not_emitting(tree)
    scopes: dict[str, set[str]] = {}

    def visit(node: ast.AST, scope: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = f"{scope}.{child.name}" if scope else child.name
            elif isinstance(child, ast.Name) and id(child) not in skipped:
                scopes.setdefault(child.id, set()).add(scope)
            visit(child, inner)

    visit(tree, "")
    return scopes


def _catalog_imports(source: str) -> dict[str, str]:
    """Local name to catalog class for each event class the module imports from the catalog."""
    return {
        alias.asname or alias.name: alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.module.startswith(_CATALOG_MODULE)
        for alias in node.names
    }


@pytest.fixture(scope="module")
def python_references() -> dict[Surface, set[str]]:
    return {
        surface: set().union(
            *(_python_references(text).keys() for _, text in _event_sources(roots))
        )
        for surface, roots in ((Surface.SERVER, _SERVER_SOURCES), (Surface.VOICE, _VOICE_SOURCES))
    }


@pytest.fixture(scope="module")
def emitter_sites() -> dict[str, set[tuple[str, str]]]:
    """Every (file, function) that names each catalog class it imports, under whatever local name."""
    sites: dict[str, set[tuple[str, str]]] = {}
    for relative, text in _event_sources(_EMITTER_SITE_SOURCES):
        if relative.startswith(_ANALYTICS_PACKAGE):
            continue
        imported = _catalog_imports(text)
        for name, scopes in _python_references(text).items():
            if name in imported:
                sites.setdefault(imported[name], set()).update(
                    (relative, scope) for scope in scopes
                )
    return sites


@pytest.fixture(scope="module")
def typescript_sources() -> dict[Surface, str]:
    return {
        Surface.WEB: "\n".join(_source_files(_WEB_SOURCES, (".ts", ".tsx"))),
        Surface.BOT: "\n".join(_source_files(_BOT_SOURCES, (".ts",))),
    }


@pytest.mark.parametrize("name", list(CATALOG))
def test_every_event_name_is_domain_action(name: str) -> None:
    assert EVENT_NAME_PATTERN.fullmatch(name), name


@pytest.mark.parametrize("name", ["rate_limit_hit", "chat", "Chat:Sent", "chat:", ":sent", "a:b:c"])
def test_a_name_that_is_not_domain_action_cannot_be_defined(name: str) -> None:
    with pytest.raises(CatalogError, match="domain:action"):
        type(
            "BadName", (ServerEvent,), {"event": name, "__annotations__": {"event": ClassVar[str]}}
        )


def test_a_second_event_with_a_taken_name_cannot_be_defined() -> None:
    with pytest.raises(CatalogError, match="already"):
        type(
            "Duplicate",
            (WebEvent,),
            {"event": "chat:message_submitted", "__annotations__": {"event": ClassVar[str]}},
        )


def test_a_free_text_property_cannot_be_defined() -> None:
    """A bare str would let message text, names or emails ride along as a property."""
    with pytest.raises(CatalogError, match="not a count, enum, id kind"):
        type(
            "FreeText",
            (ServerEvent,),
            {"event": "test:free_text", "__annotations__": {"event": ClassVar[str], "text": str}},
        )


@pytest.mark.parametrize("name", list(CATALOG))
def test_no_catalog_property_accepts_free_text(name: str) -> None:
    """Every str-typed property is an id kind, so a sentence or an email fails validation."""
    for field in CATALOG[name].model_fields.values():
        assert field.annotation is not None
        definition = (field.annotation, field)
        probe = create_model("Probe", value=definition)
        for text in ("hello there, it is me", "someone@example.com"):
            with pytest.raises(ValidationError):
                probe.model_validate({"value": text})


@pytest.mark.parametrize("kind", [Identifier, ModelId, ObjectIdStr, CurrencyCode, Emoji, UrlPath])
def test_every_id_kind_rejects_whitespace_and_email(kind: TypeForm[str]) -> None:
    adapter: TypeAdapter[str] = TypeAdapter(kind)
    for text in ("two words", "someone@example.com", ""):
        with pytest.raises(ValidationError):
            adapter.validate_python(text)


@pytest.mark.parametrize(
    "model",
    [
        "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
        "openai/gpt-6-luna",
        "~typesafe/jev-latest",
        "gpt-5.6-luna",
    ],
)
def test_an_llm_call_event_carries_every_served_model_id(model: str) -> None:
    """Workers AI ids start with "@"; Identifier rejected them and dropped every such call's event."""
    event = AiLlmCallCompleted.model_validate(
        {
            "feature": "chat",
            "agent_name": "comms_agent",
            "background": False,
            "charge_to_budget": True,
            "model": model,
            "model_served": model,
            "input_tokens": 1,
            "output_tokens": 1,
            "cached_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 2,
            "cost_usd": 0.0,
            "cost_source": "table",
            "status": "ok",
            "llm_call_id": "6af729261de61602f38f0368",
        }
    )

    assert (event.model, event.model_served) == (model, model)


def test_a_bot_turn_stream_id_takes_a_padded_whatsapp_message_id() -> None:
    """WhatsApp wamids are base64 and may end in "="; Identifier rejected them and 500ed every turn."""
    stream_id = "whatsapp:wamid.HBgMOTE4ODg0NTU3NDk0FQIAEhggQThEMDk4RDg4REU5MTgxOAA="

    event = ChatMessageSubmitted(
        source="whatsapp", has_files=False, stream_id=stream_id, is_retry=False
    )

    assert event.stream_id == stream_id


def test_a_model_id_takes_an_at_sign_only_as_its_first_character() -> None:
    adapter: TypeAdapter[str] = TypeAdapter(ModelId)

    for text in ("someone@example.com", "@", "@cf/a@b"):
        with pytest.raises(ValidationError):
            adapter.validate_python(text)


def test_the_renamed_rate_limit_event_keeps_its_old_name_on_record() -> None:
    assert RateLimitHit.event == "rate_limit:hit"
    assert RateLimitHit.previous_names == ("rate_limit_hit",)


@pytest.mark.parametrize(
    "name", ["chat:style_guard_regenerated", "onboarding:integrations_submitted"]
)
def test_never_emitted_events_are_gone(name: str) -> None:
    assert name not in CATALOG


@pytest.mark.parametrize("name", list(CATALOG))
def test_every_event_has_an_emitter(
    name: str,
    python_references: dict[Surface, set[str]],
    typescript_sources: dict[Surface, str],
) -> None:
    """A catalog entry nothing emits is a dashboard tile that reads zero forever."""
    model = CATALOG[name]
    if model.owner in python_references:
        # A name reference, not "Name(": some emitters pick the class first, then build it.
        assert model.__name__ in python_references[model.owner], f"nothing emits {model.__name__}"
    else:
        assert f'"{name}"' in typescript_sources[model.owner], (
            f"no {model.owner} source names {name}"
        )


@pytest.mark.parametrize(
    "name", [name for name, model in CATALOG.items() if model.owner in _ATTRIBUTED_OWNERS]
)
def test_every_server_and_voice_event_has_one_emitter(
    name: str, emitter_sites: dict[str, set[tuple[str, str]]]
) -> None:
    """One action, one emitter: a second function building the same event is how double counts start."""
    sites = sorted(emitter_sites.get(CATALOG[name].__name__, set()))
    allowed = _MULTI_SITE_EVENTS[name][0] if name in _MULTI_SITE_EVENTS else 1
    where = "\n".join(f"  {path}: {scope or '<module>'}" for path, scope in sites)
    assert len(sites) <= allowed, (
        f"{name} is built in {len(sites)} functions, allowed {allowed}; converge it:\n{where}"
    )
    assert len(sites) == allowed, (
        f"{name} is built in {len(sites)} functions, expected {allowed}: "
        "no site, or a shrunken _MULTI_SITE_EVENTS entry to match"
    )


def test_every_multi_site_entry_names_a_server_or_voice_event() -> None:
    for name, (count, _) in _MULTI_SITE_EVENTS.items():
        assert CATALOG[name].owner in _ATTRIBUTED_OWNERS, name
        assert count > 1, f"{name}: one site needs no entry"


def test_each_function_that_builds_an_event_is_one_site() -> None:
    source = (
        "def charge():\n"
        "    capture(uid, PaymentFailed())\n"
        "    capture(other, PaymentFailed(retry=True))\n"
        "class Webhook:\n"
        "    def on_failure(self):\n"
        "        event_cls = PaymentFailed\n"
        "        capture(uid, event_cls())\n"
    )
    assert _python_references(source)["PaymentFailed"] == {"charge", "Webhook.on_failure"}


def test_only_a_class_imported_from_the_catalog_is_an_event() -> None:
    source = (
        "from shared.py.analytics.catalog.hil import ApprovalDecided as ApprovalDecidedEvent\n"
        "from app.models.log import IntegrationConnected\n"
    )
    assert _catalog_imports(source) == {"ApprovalDecidedEvent": "ApprovalDecided"}


def test_a_type_alias_type_check_or_event_name_read_is_not_an_emitter() -> None:
    source = (
        "Lifecycle: TypeAlias = PaymentFailed | PaymentSucceeded\n"
        "type Failure = PaymentFailed\n"
        "def f(event):\n"
        "    if isinstance(event, PaymentFailed):\n"
        "        return PaymentFailed.event\n"
    )
    assert "PaymentFailed" not in _python_references(source)


def test_an_import_comment_docstring_or_annotation_is_not_an_emitter() -> None:
    source = (
        "from shared.py.analytics.catalog.billing import PaymentFailed\n"
        "def f(event: PaymentFailed) -> PaymentFailed:\n"
        '    """PaymentFailed is captured elsewhere."""\n'
        "    # PaymentFailed\n"
        "    return event\n"
    )
    assert "PaymentFailed" not in _python_references(source)


def test_a_class_picked_before_it_is_built_is_an_emitter() -> None:
    source = (
        "event_cls = PaymentFailed if failed else PaymentSucceeded\ncapture(uid, event_cls())\n"
    )
    assert {"PaymentFailed", "PaymentSucceeded"} <= _python_references(source).keys()


def test_the_generated_typescript_matches_the_catalog() -> None:
    assert EVENTS_TS.read_text(encoding="utf-8") == render_typescript(), (
        "run `mise analytics:types`"
    )


def test_the_exported_catalog_json_matches_the_catalog() -> None:
    committed = json.loads(CATALOG_JSON.read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(export_catalog())), "run `mise analytics:types`"


@pytest.mark.parametrize("name", list(CATALOG))
def test_every_event_has_a_daily_budget(name: str) -> None:
    """The volume alert reads it; an event with none could loop unnoticed."""
    assert CATALOG[name].budget_per_user_day >= 1


def test_an_event_without_a_budget_cannot_be_defined() -> None:
    with pytest.raises(CatalogError, match="budget_per_user_day"):
        type(
            "NoBudget",
            (ServerEvent,),
            {"event": "test:no_budget", "__annotations__": {"event": ClassVar[str]}},
        )


@pytest.mark.parametrize(
    "name", [name for name, model in CATALOG.items() if model.owner in _ATTRIBUTED_OWNERS]
)
def test_every_server_and_voice_event_requires_attribution(name: str) -> None:
    """The base properties are required in the exported schema, so a tile may rely on them."""
    exported = json.loads(CATALOG_JSON.read_text(encoding="utf-8"))
    [event] = [event for event in exported["events"] if event["event"] == name]
    base = exported["base_properties"][event["base_properties"]]
    assert set(base["required"]) == {"actor", "trigger", "surface"}


def test_an_event_property_cannot_shadow_the_attribution() -> None:
    with pytest.raises(CatalogError, match="shadow"):
        type(
            "Shadowing",
            (ServerEvent,),
            {
                "event": "test:shadowing",
                "budget_per_user_day": 10,
                "__annotations__": {
                    "event": ClassVar[str],
                    "budget_per_user_day": ClassVar[int],
                    "surface": bool,
                },
            },
        )


def test_the_active_user_mark_is_gated_to_once_a_day() -> None:
    assert UserActive.event in CATALOG
    assert UserActive.budget_per_user_day == 1
    assert UserActive.at_most_once_ttl is not None
    assert UserActive.at_most_once_ttl >= timedelta(days=1)
