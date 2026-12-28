"""Only the provider modules may build a model client or call a model provider's endpoint.

Every model call writes its ``llm_calls`` row inside the module that talks to the
provider: the recorded chat clients (``app/agents/llm/recorded.py``) and the raw
callers that run under ``recorded_call``. A client built anywhere else spends money
with no row, which is how fold summaries, tool digests, JEV decisions and embeddings
went unrecorded until December 2026.

Three findings:

1. a LangChain chat or embedding class from a provider's package is *called*
   (built). Refused everywhere, the provider modules included: they build the
   recorded subclass. Subclassing one is allowed only in a provider module;
2. a provider SDK's client, or a provider endpoint (its URL, its URL constant or
   its API path), is used outside the raw provider modules;
3. a raw provider module that never uses ``recorded_call``.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
import re

from _common import Violation, parse_module

RULE = "provider-boundary"
WHY = (
    "a model client built, or a provider called, outside the provider modules costs money "
    "that no llm_calls row records"
)
DOC = "tools/lints/README.md#provider-boundary"

_APP = "/app/"
_RECORDED = "app/agents/llm/recorded.py"

#: The modules that may subclass a provider's LangChain class, to correct it or to record it.
SUBCLASSING_MODULES = frozenset(
    {
        _RECORDED,
        "app/agents/llm/openai_compatible.py",
        "app/agents/llm/openai_direct.py",
        "app/agents/llm/workers_ai.py",
        "app/agents/tools/core/store.py",
    }
)

#: The modules that call a provider without LangChain, each under ``recorded_call``.
RAW_MODULES = frozenset(
    {
        "app/agents/llm/hosted_image.py",
        "app/agents/llm/openai_sdk.py",
        "app/agents/tools/core/store.py",
        "app/embeddings/hosted.py",
        "app/services/hil/jev_client.py",
        "app/services/providers/provider_probe_service.py",
    }
)

#: Where endpoints are written down or assembled, and nothing is called.
_ENDPOINT_OWNERS = frozenset(
    {
        # Data for calls that run on the user's own key, so GAIA pays for none of them.
        "app/config/connector_catalog/rest.py",
        "app/constants/llm.py",
        "app/services/providers/provider_credentials_service.py",
    }
)

#: Packages whose every class is a client.
_LANGCHAIN_PACKAGES = (
    "langchain_anthropic",
    "langchain_aws",
    "langchain_cohere",
    "langchain_deepseek",
    "langchain_fireworks",
    "langchain_google_genai",
    "langchain_google_vertexai",
    "langchain_groq",
    "langchain_mistralai",
    "langchain_ollama",
    "langchain_openai",
    "langchain_openrouter",
    "langchain_together",
    "langchain_xai",
)
#: Factories that pick a client for the caller.
_LANGCHAIN_FACTORIES = frozenset({"init_chat_model", "init_embeddings"})

#: SDK module -> the names in it that are clients; everything else in it is a type or an error.
_SDK_CLIENTS: dict[str, re.Pattern[str]] = {
    "anthropic": re.compile(r"(Async)?Anthropic\w*"),
    "cohere": re.compile(r"(Async)?Client(V2)?"),
    "google.genai": re.compile(r"Client"),
    "groq": re.compile(r"(Async)?Groq"),
    "litellm": re.compile(r"a?(completion|embedding|image_generation|transcription|responses)"),
    "mistralai": re.compile(r"Mistral"),
    "openai": re.compile(r"(Async)?(Azure)?OpenAI"),
    "openrouter": re.compile(r"OpenRouter"),
}

_ENDPOINT_CONSTANTS = frozenset(
    {
        "CLOUDFLARE_AI_API_URL",
        "HOSTED_IMAGE_GENERATION_URL",
        "OPENAI_API_URL",
        "OPENROUTER_API_URL",
    }
)
_ENDPOINT_TEXT = re.compile(
    r"://(api\.(openai|anthropic|deepseek|groq|mistral|cohere|together|x)\.(com|ai|xyz)"
    r"|openrouter\.ai/api|generativelanguage\.googleapis\.com"
    r"|api\.cloudflare\.com/client/v4/accounts/[^/]+/ai)"
    r"|/chat/completions\b|/embeddings$|/images/generations\b|/audio/transcriptions\b"
    r"|alpha/decisions\b|:(stream)?[gG]enerateContent\b"
)

_BUILD_RECORDED = (
    "build the recorded class of the same name from app.agents.llm.recorded, or get a client from "
    "app.agents.llm.client (resolve_model, init_llm)"
)
_USE_PROVIDER_MODULE = (
    "call the provider module that owns this API (app.agents.llm.openai_sdk, app.embeddings, "
    "app.services.hil.jev_client), or add the operation there under recorded_call"
)


def _in_langchain(module: str) -> bool:
    return any(module == name or module.startswith(f"{name}.") for name in _LANGCHAIN_PACKAGES)


def _is_sdk_client(module: str, name: str) -> bool:
    pattern = _SDK_CLIENTS.get(module)
    return pattern is not None and pattern.fullmatch(name) is not None


class _Imports:
    """What each local name of one module stands for, as (module, name); a module's own name is ""."""

    def __init__(self, tree: ast.AST) -> None:
        self._names: dict[str, tuple[str, str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for alias in node.names:
                    self._names[alias.asname or alias.name] = (node.module, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self._names[alias.asname or alias.name] = (alias.name, "")

    def resolve(self, node: ast.expr) -> tuple[str, str] | None:
        """Return the imported thing an expression names: ``ChatOpenAI``, ``openai.AsyncOpenAI``."""
        dotted = _dotted(node)
        if dotted is None:
            return None
        if dotted in self._names:
            return self._names[dotted]
        owner, _, name = dotted.rpartition(".")
        module, imported = self._names.get(owner, ("", ""))
        if not module:
            return None
        return (f"{module}.{imported}" if imported else module), name


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (owner := _dotted(node.value)) is not None:
        return f"{owner}.{node.attr}"
    return None


def _docstrings(tree: ast.AST) -> set[int]:
    """Return the ids of the constants that are docstrings, which may name any URL."""
    found: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
            found.add(id(body[0].value))
    return found


def _clients(tree: ast.AST, rel: str) -> Iterator[tuple[int, str, str]]:
    """Yield (line, detail, fix) for each client built, or subclassed, where it may not be."""
    imports = _Imports(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (target := imports.resolve(node.func)) is not None:
            module, name = target
            langchain = _in_langchain(module) and name[:1].isupper()
            if langchain or (module.startswith("langchain") and name in _LANGCHAIN_FACTORIES):
                yield (
                    node.lineno,
                    f"builds {module}.{name}, whose calls no row records",
                    _BUILD_RECORDED,
                )
            elif _is_sdk_client(module, name) and rel not in RAW_MODULES:
                yield (
                    node.lineno,
                    f"builds {module}.{name} outside a provider module",
                    _USE_PROVIDER_MODULE,
                )
        elif isinstance(node, ast.ClassDef) and rel not in SUBCLASSING_MODULES:
            for base in node.bases:
                target = imports.resolve(base)
                if target is not None and _in_langchain(target[0]):
                    yield node.lineno, f"subclasses {target[0]}.{target[1]}", _BUILD_RECORDED


def _endpoints(tree: ast.AST, rel: str) -> Iterator[tuple[int, str, str]]:
    """Yield (line, detail, fix) for each provider endpoint named where none may be called."""
    if rel in RAW_MODULES or rel in _ENDPOINT_OWNERS:
        return
    docstrings = _docstrings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in _ENDPOINT_CONSTANTS:
            yield node.lineno, f"uses {node.id}", _USE_PROVIDER_MODULE
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and (found := _ENDPOINT_TEXT.search(node.value)) is not None
        ):
            yield (
                node.lineno,
                f"names the provider endpoint {found.group()!r}",
                _USE_PROVIDER_MODULE,
            )


def _unrecorded(tree: ast.AST, rel: str) -> Iterator[tuple[int, str, str]]:
    """Yield a finding for a raw provider module that never opens a recorded call."""
    if rel not in RAW_MODULES:
        return
    called = (_dotted(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call))
    if "recorded_call" not in called:
        yield (
            1,
            "calls a provider and never opens recorded_call",
            "make each request inside `async with recorded_call(...)` (app.services.llm_metering)",
        )


def check(files: list[Path]) -> list[Violation]:
    violations: list[Violation] = []
    for path in files:
        posix = path.as_posix()
        if _APP not in posix:
            continue
        rel = posix[posix.rindex(_APP) + 1 :]
        tree = parse_module(path)
        for find in (_clients, _endpoints, _unrecorded):
            violations.extend(
                Violation(path=path, line=line, detail=detail, fix=fix)
                for line, detail, fix in find(tree, rel)
            )
    return violations
