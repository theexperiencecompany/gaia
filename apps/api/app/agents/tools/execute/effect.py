"""What a tool may do (READ or WRITE), and the one check that refuses a write to a read-only caller.

Sources, first that speaks wins: the registry's declared read set (in-repo tools), the tool's
own metadata (MCP readOnlyHint/destructiveHint, Composio tags), then, once a write-intent
token in its name or description is ruled out, a cheap model judging the name, description
and full input schema. That verdict is cached per tool shape and classifier (the prompt and
the model judging), so a tool is judged again when either changes, and every verdict expires
after TOOL_READ_ONLY_VERDICT_TTL. A tool that cannot be shown to only read is WRITE.
"""

import hashlib
import json
import re

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from app.agents.llm.client import SILENT_LLM_CONFIG, StructuredCallOptions, ainvoke_structured
from app.agents.llm.lane import one_shot_lane
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.hil import (
    COMPOSIO_TAGS_METADATA_KEY,
    COMPOSIO_WRITE_TAGS,
    HIL_LLM_TIMEOUT_SECONDS,
    MCP_DESTRUCTIVE_HINT,
    MCP_READ_ONLY_HINT,
    WRITE_INTENT_TOKENS,
)
from app.constants.log_tags import LogTag
from app.db.repositories.hil import tool_read_only_verdict_repository
from app.models.agent_models import AgentConfigurable
from app.models.execute_models import AllowedEffect, DispatchError, DispatchErrorKind, ToolEffect
from app.models.hil_models import ToolReadOnlyVerdict
from app.services.hil.prompts import TOOL_READ_ONLY_PROMPT
from app.services.hil.utils import tool_schema, untrusted_fence
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from shared.py.wide_events import log

_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_NON_LETTERS = re.compile(r"[^a-z]+")


class _ReadOnlyJudgement(BaseModel):
    has_side_effects: bool = Field(
        description="True if calling the tool could change any state, anywhere, or contact anyone."
    )
    certain: bool = Field(description="False if the name, description or schema leave any doubt.")
    rationale: str = Field(default="", description="One short sentence of reasoning.")


async def tool_effect(resolved: ResolvedTool) -> ToolEffect:
    """Return what the tool may do; WRITE whenever no source can show it only reads. Never raises."""
    if resolved.declared_effect is not None:
        return resolved.declared_effect
    tool = resolved.tool
    declared = declared_effect(tool)
    if declared is not None:
        return declared
    if voices_write_intent(tool.name, tool.description):
        return ToolEffect.WRITE
    try:
        return await _judged(tool)
    except Exception as e:
        log.error(
            f"{LogTag.TOOL} tool effect judge failed; treating the tool as writing",
            tool_name=tool.name,
            error_type=type(e).__name__,
        )
        return ToolEffect.WRITE


async def reads_only(resolved: ResolvedTool | None) -> bool:
    """Whether the tool is shown to only read; None, a name that is no tool, never is."""
    return resolved is not None and await tool_effect(resolved) is ToolEffect.READ


_WRITE_REFUSED_HINT = (
    "Nothing was run. Do not retry it. Use a tool that only reads, "
    "or tell the user this needs write access."
)


async def app_write_refusal(resolved: ResolvedTool) -> DispatchError | None:
    """Refuse a connected app's writing tool to a caller that may only read from apps."""
    if not await writes_to_an_app(resolved):
        return None
    log.warning(
        f"{LogTag.TOOL} app write refused on an apps-read-only space", tool_name=resolved.name
    )
    return DispatchError(
        kind=DispatchErrorKind.READ_ONLY,
        detail=f"'{resolved.name}' can change a connected app, and this run may only read from apps.",
        hint=_WRITE_REFUSED_HINT,
    )


async def effect_refusal(
    allowed: AllowedEffect, tool_name: str, resolved: ResolvedTool | None
) -> DispatchError | None:
    """Refuse a WRITE tool on a READ_ONLY caller; None when the caller may run it.

    resolved is None for a name that is no tool (a ticket, an unresolvable name): nothing
    shows it only reads, so a READ_ONLY caller is refused it.
    """
    if allowed is AllowedEffect.READ_WRITE or await reads_only(resolved):
        return None
    log.warning(f"{LogTag.TOOL} write refused on a read-only space", tool_name=tool_name)
    return DispatchError(
        kind=DispatchErrorKind.READ_ONLY,
        detail=f"'{tool_name}' can change data, and this run or connection may only read.",
        hint=_WRITE_REFUSED_HINT,
    )


def run_effect(configurable: AgentConfigurable) -> AllowedEffect:
    """Return what a graph run may do: READ_ONLY when its configurable marks it read-only."""
    return AllowedEffect.READ_ONLY if configurable.get("read_only") else AllowedEffect.READ_WRITE


def declared_effect(tool: BaseTool) -> ToolEffect | None:
    """Return what the tool's own metadata says it does; None when it says nothing.

    MCP: a true destructiveHint is WRITE, else a present readOnlyHint decides (only true
    reads). Composio: a tags list declares, READ when tagged readOnlyHint with no write tag.
    """
    metadata = tool.metadata
    if metadata is None:
        return None
    annotations = metadata.get(MCP_ANNOTATIONS_METADATA_KEY)
    if isinstance(annotations, dict):
        if annotations.get(MCP_DESTRUCTIVE_HINT) is True:
            return ToolEffect.WRITE
        if MCP_READ_ONLY_HINT in annotations:
            return _effect_when(annotations[MCP_READ_ONLY_HINT] is True)
    tags = metadata.get(COMPOSIO_TAGS_METADATA_KEY)
    if isinstance(tags, list | tuple | frozenset | set):
        return _effect_when(
            MCP_READ_ONLY_HINT in tags and not COMPOSIO_WRITE_TAGS.intersection(tags)
        )
    return None


def _effect_when(reads: bool) -> ToolEffect:
    return ToolEffect.READ if reads else ToolEffect.WRITE


def _words(text: str) -> list[str]:
    """Split snake, kebab, dotted and camel case text into lowercase words."""
    return [
        word for word in _NON_LETTERS.split(_CAMEL_BOUNDARY.sub(r"\1 \2", text).lower()) if word
    ]


def _base_forms(word: str, *, past_tense: bool) -> set[str]:
    """Return the word and the base verbs it may inflect; past tense only when asked."""
    forms = {word}
    if word.endswith("s"):
        forms.update({word[:-1], word[:-2]})
    if word.endswith("ing"):
        stem = word[:-3]
        forms.update({stem, stem + "e", stem[:-1]})
    if past_tense and word.endswith("ed"):
        forms.update({word[:-1], word[:-2], word[:-3]})
    return forms


def _has_write_intent(words: list[str], *, past_tense: bool) -> bool:
    return any(WRITE_INTENT_TOKENS & _base_forms(word, past_tense=past_tense) for word in words)


def voices_write_intent(name: str, description: str = "") -> bool:
    """Whether the name or description carries a write-intent token.

    A description's past participles describe data ("issues created this week"), so only
    its present forms count as intent; the name counts every inflection.
    """
    in_name = _has_write_intent(_words(name), past_tense=True)
    in_description = _has_write_intent(_words(description), past_tense=False)  # pragma: no mutate
    return in_name or in_description


def tool_shape_hash(tool: BaseTool) -> str:
    """Hash the tool's name, description and input schema; any change means a new verdict."""
    shape = {"name": tool.name, "description": tool.description, "schema": tool_schema(tool)}
    return hashlib.sha256(json.dumps(shape, sort_keys=True, default=str).encode()).hexdigest()


async def _judged(tool: BaseTool) -> ToolEffect:
    """Return the cached verdict for this tool shape, judging and caching it on first sight."""
    shape_hash = tool_shape_hash(tool)
    classifier = classifier_fingerprint()
    cached = await tool_read_only_verdict_repository.find_verdict(shape_hash, classifier)
    if cached is not None:
        return _effect_when(cached.read_only)
    verdict = await _classify(tool, shape_hash, classifier)
    await tool_read_only_verdict_repository.upsert_verdict(verdict)
    log.info(
        "hil.tool_read_only_classified",
        tool_name=tool.name,
        tool_hash=shape_hash,
        read_only=verdict.read_only,
        rationale=verdict.rationale,
    )
    return _effect_when(verdict.read_only)


async def writes_to_an_app(resolved: ResolvedTool | None) -> bool:
    """Return whether the tool is a connected app's own tool (Composio or MCP) that writes.

    A name nothing resolves cannot run, so it changes nothing.
    """
    return (
        resolved is not None
        and resolved.is_integration
        and await tool_effect(resolved) is ToolEffect.WRITE
    )


def classifier_fingerprint() -> str:
    """Name what judges a tool now: the model the judgement runs on and the prompt it reads."""
    lane = one_shot_lane(StructuredCallOptions().use)
    prompt = hashlib.sha256(TOOL_READ_ONLY_PROMPT.encode()).hexdigest()
    return f"{lane.provider}:{lane.model}:{prompt}"


async def _classify(tool: BaseTool, shape_hash: str, classifier: str) -> ToolReadOnlyVerdict:
    """Ask the helper model about a TOOL, not a request: unattributed, as it runs once per shape."""
    judgement = await ainvoke_structured(
        _ReadOnlyJudgement,
        TOOL_READ_ONLY_PROMPT.format(
            nonce=untrusted_fence(),
            name=tool.name,
            description=tool.description or "(none provided)",
            schema=json.dumps(tool_schema(tool), sort_keys=True, default=str),
        ),
        label="hil_tool_read_only_classification",
        config=SILENT_LLM_CONFIG,
        options=StructuredCallOptions(timeout=HIL_LLM_TIMEOUT_SECONDS),
    )
    return ToolReadOnlyVerdict(
        tool_hash=shape_hash,
        classifier=classifier,
        tool_name=tool.name,
        read_only=judgement.certain and not judgement.has_side_effects,
        rationale=judgement.rationale,
    )
