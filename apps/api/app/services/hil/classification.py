"""Classify whether a tool is destructive for the HIL approval gate.

Resolution order (first match wins), each verdict naming its HilGuardSource:
1. Exempt orchestration/plumbing tools: safe.
2. A server-declared MCP destructiveHint: destructive. Escalation-only: an untrusted
   server may flag danger but never clear it; a true hint gates even a reviewed-safe flag.
3. The reviewed list, then an internal tool's registry flag; never read for an MCP tool,
   so a same-named registry tool cannot lend it its verdict.
4. A stored verdict, keyed by hil_tool_key so two MCP servers never share one, and by the
   server's own description, so a renamed MCP tool and its settings row read one verdict.
Steps 1-4 are known_source, which settings, chat rules and discovery read: it never calls
the model, and a tool it cannot place asks. Only the gate (destructive_source) then runs
5. a one-shot model classification, stored in Postgres so the registry flag stays reviewed.

Any failure resolves to destructive (fail closed).
"""

from enum import Enum
import hashlib
from typing import TypeAlias

from cachetools import TTLCache
from langchain_core.tools import BaseTool
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from app.agents.llm.client import SILENT_LLM_CONFIG, StructuredCallOptions, ainvoke_structured
from app.agents.tools.core.registry import get_tool_registry
from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.hil import (
    HIL_CLASSIFICATION_CACHE_SIZE,
    HIL_CLASSIFICATION_CACHE_TTL_SECONDS,
    HIL_EXEMPT_TOOLS,
    HIL_LLM_TIMEOUT_SECONDS,
)
from app.constants.log_tags import LogTag
from app.db.repositories.hil import hil_tool_risk_repository
from app.models.hil_models import HILToolRiskRecord
from app.services.hil.prompts import TOOL_CLASSIFY_PROMPT
from app.services.hil.tool_key import MCPToolIdentity, mcp_tool_identity, mcp_tool_key
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.mcp.tool_naming import server_identity
from shared.py.approvals import HilGuardSource
from shared.py.wide_events import log

#: Stored verdicts by (hil_tool_key, description hash), so a gated call skips the Postgres read.
_VERDICTS: TTLCache[tuple[str, str], bool] = TTLCache(
    maxsize=HIL_CLASSIFICATION_CACHE_SIZE, ttl=HIL_CLASSIFICATION_CACHE_TTL_SECONDS
)


class _ClassifyResult(BaseModel):
    is_destructive: bool = Field(description="True if the tool is destructive.")
    rationale: str = Field(default="", description="One short sentence of reasoning.")


class NotClassified(Enum):
    """No reviewer, hint or stored verdict covers the tool yet; the gate would ask the model."""

    NOT_CLASSIFIED = "not_classified"


#: A known reading, or NOT_CLASSIFIED; any value but None means the gate asks by default.
KnownSource: TypeAlias = HilGuardSource | NotClassified | None


async def known_source(
    tool_name: str,
    description: str,
    *,
    destructive_hint: bool | None = None,
    mcp_tool: MCPToolIdentity | None = None,
) -> KnownSource:
    """Return the gate's reading of tool_name from what is already known; never calls the model.

    destructive_hint is the caller-read MCP destructiveHint (see mcp_destructive_hint);
    mcp_tool scopes the stored verdict to that MCP server. Fails closed.
    """
    if tool_name in HIL_EXEMPT_TOOLS:
        return None
    # Escalation-only (see module docstring): a true hint gates even over a reviewed-safe flag.
    if destructive_hint is True:
        return HilGuardSource.MCP_HINT
    try:
        if mcp_tool is None:
            # A toolkit registers in a process on first use; its reviewed list decides anyway.
            reviewed = curated_flag(tool_name)
            if reviewed is not None:
                return HilGuardSource.REVIEWED_LIST if reviewed else None
            flag = (await get_tool_registry()).is_tool_destructive(tool_name)
            if flag is not None:
                return HilGuardSource.REGISTRY if flag else None
        stored = await _cached_classification(
            _verdict_key(tool_name, mcp_tool), _description_hash(description)
        )
    except Exception as e:
        return _failed_closed(tool_name, e)
    if stored is None:
        return NotClassified.NOT_CLASSIFIED
    return HilGuardSource.CLASSIFIED if stored else None


async def destructive_source(
    tool_name: str,
    description: str,
    *,
    destructive_hint: bool | None = None,
    mcp_tool: MCPToolIdentity | None = None,
) -> HilGuardSource | None:
    """Return why the gate guards tool_name, or None when it need not; classifies it once if unknown."""
    known = await known_source(
        tool_name, description, destructive_hint=destructive_hint, mcp_tool=mcp_tool
    )
    if known is not NotClassified.NOT_CLASSIFIED:
        return known
    try:
        return await _classify_now(tool_name, _verdict_key(tool_name, mcp_tool), description)
    except Exception as e:
        return _failed_closed(tool_name, e)


async def tool_guard(tool_name: str, tool: BaseTool | None) -> HilGuardSource | None:
    """Return why the gate guards a call to tool, read from the live tool; None when it runs."""
    return await destructive_source(
        tool_name,
        classified_description(tool),
        destructive_hint=mcp_destructive_hint(tool),
        mcp_tool=mcp_tool_identity(tool),
    )


async def asks_by_default(tool_name: str, tool: BaseTool | None) -> bool:
    """Return whether the gate asks before tool runs, from what is known; never calls the model.

    A tool no call has classified yet asks, as the gate does until it learns otherwise.
    """
    known = await known_source(
        tool_name,
        classified_description(tool),
        destructive_hint=mcp_destructive_hint(tool),
        mcp_tool=mcp_tool_identity(tool),
    )
    return known is not None


def classified_description(tool: BaseTool | None) -> str:
    """Return the description a tool is classified by: an MCP tool's server's own, before any rename note."""
    if tool is None:
        return ""
    if mcp_tool_identity(tool) is not None:
        return server_identity(tool)[1]
    return tool.description


def curated_flag(tool_name: str) -> bool | None:
    """Return the reviewed verdict for a Composio slug, or None when its integration is uncurated."""
    integration = get_integration_by_tool_slug(tool_name)
    return integration.asks_first(tool_name) if integration else None


def mcp_destructive_hint(tool: BaseTool | None) -> bool | None:
    """Return True only when an MCP tool declares itself destructive.

    Honors the destructiveHint annotation SanitizingLangChainAdapter
    stashes on tool metadata. Escalation-only (see module docstring): a falsey
    or missing hint yields None (defer), never False.
    """
    metadata = getattr(tool, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    annotations = metadata.get(MCP_ANNOTATIONS_METADATA_KEY)
    if not isinstance(annotations, dict):
        return None
    if ToolAnnotations.model_validate(annotations).destructiveHint is True:
        return True
    return None


async def _classify_now(tool_name: str, key: str, description: str) -> HilGuardSource | None:
    """Classify a tool no stored verdict covers with the model, and store the verdict under key.

    When another process stored its verdict first, that one is the answer, read as CLASSIFIED.
    """
    result = await _classify_with_llm(tool_name, description)
    stored = await _persist_classification(key, _description_hash(description), result)
    if not stored:
        return None
    return HilGuardSource.CLASSIFIED_NOW if result.is_destructive else HilGuardSource.CLASSIFIED


def _verdict_key(tool_name: str, mcp_tool: MCPToolIdentity | None) -> str:
    return mcp_tool_key(mcp_tool) if mcp_tool is not None else tool_name


def _failed_closed(tool_name: str, error: Exception) -> HilGuardSource:
    # Every failure mode (registry/LLM/database down, unknown tool) gates rather than
    # let a possibly-destructive call run unattended.
    log.warning(
        f"{LogTag.HIL} Failed to classify, failing closed",
        tool_name=tool_name,
        error=str(error),
        error_type=type(error).__name__,
    )
    return HilGuardSource.CLASSIFY_FAILED


async def _cached_classification(key: str, description_hash: str) -> bool | None:
    """Return a prior classification for this exact tool+description, or None."""
    verdict = _VERDICTS.get((key, description_hash))
    if verdict is not None:
        return verdict
    record = await hil_tool_risk_repository.find_classification(key, description_hash)
    if record is None:
        return None
    _VERDICTS[key, description_hash] = record.is_destructive
    return record.is_destructive


async def _classify_with_llm(tool_name: str, description: str) -> _ClassifyResult:
    """Classify a TOOL, not a request — deliberately carries no user attribution.

    The verdict is cached per tool+description and shared by every user, so billing
    its COGS to whichever user triggered the first classification would be
    arbitrary. The unattributed-spend warning from ainvoke_structured is expected
    here, and rare: this runs once per tool, not per call.
    """
    return await ainvoke_structured(
        _ClassifyResult,
        TOOL_CLASSIFY_PROMPT.format(name=tool_name, description=description or "(none provided)"),
        label="hil_tool_classification",
        config=SILENT_LLM_CONFIG,
        options=StructuredCallOptions(timeout=HIL_LLM_TIMEOUT_SECONDS),
    )


async def _persist_classification(key: str, description_hash: str, result: _ClassifyResult) -> bool:
    """Store the classification unless one is stored already, and cache and return the stored verdict.

    The description_hash key means only a changed description re-classifies.
    """
    record = HILToolRiskRecord(
        tool_name=key,
        description_hash=description_hash,
        is_destructive=result.is_destructive,
        rationale=result.rationale,
    )
    stored = await hil_tool_risk_repository.store_first_classification(record)
    _VERDICTS[key, description_hash] = stored
    return stored


def _description_hash(description: str) -> str:
    return hashlib.md5(description.encode(), usedforsecurity=False).hexdigest()  # nosec B324
