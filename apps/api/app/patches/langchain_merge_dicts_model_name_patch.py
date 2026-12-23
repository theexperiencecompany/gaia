"""Stop model_name from being concatenated with itself across merged AI message chunks.

langchain_core.utils._merge.merge_dicts treats id/output_version/model_provider
as idempotent when both sides match, but not model_name — so when
ChatOpenRouter legitimately stamps response_metadata["model_name"] on two
chunks of the same stream (e.g. deepseek's reasoning + content finish
events), AIMessageChunk.__add__ concatenates the equal strings instead of
collapsing them: "x" + "x" -> "xx". UsageMetadataCallbackHandler then reads
that doubled string as the pricing lookup key, silently billing every such
call at DEFAULT_PRICING instead of its real rate.

Copies merge_dicts verbatim and adds model_name to the idempotent set, then
rebinds the name in every module that imported it directly (patching
_merge.merge_dicts alone doesn't reach them). Unreported upstream as of
langchain-core 1.x; drop once model_name joins the upstream idempotent set.
"""

from typing import Any, cast

from langchain_core.messages import (
    ai as _ai_messages,
    base as _base_messages,
    chat as _chat_messages,
    function as _function_messages,
    tool as _tool_messages,
)
from langchain_core.outputs import chat_generation as _chat_generation, generation as _generation
from langchain_core.utils import _merge as _merge_module

_IDEMPOTENT_STRING_KEYS = frozenset({"id", "output_version", "model_provider", "model_name"})

# Modules that did `from ._merge import merge_dicts` hold their own reference,
# so patching _merge alone doesn't reach them. Typed Any: the rebind writes an
# attribute typeshed doesn't declare, which ModuleType would reject.
_REBIND_TARGETS: tuple[Any, ...] = (
    _ai_messages,
    _base_messages,
    _chat_messages,
    _function_messages,
    _tool_messages,
    _chat_generation,
    _generation,
)


def _merge_value(key: str, left: object, right: object) -> object:
    """Combine two non-None values already present under the same key."""
    if type(left) is not type(right):
        msg = (
            f'additional_kwargs["{key}"] already exists in this message, but with a different type.'
        )
        raise TypeError(msg)
    if isinstance(left, str):
        if (key == "index" and left.startswith("lc_")) or (
            key in _IDEMPOTENT_STRING_KEYS and left == right
        ):
            return left
        return left + cast("str", right)
    if isinstance(left, dict):
        return merge_dicts(cast("dict[str, Any]", left), cast("dict[str, Any]", right))
    if isinstance(left, list):
        return _merge_module.merge_lists(left, cast("list[Any]", right))
    if left == right:
        return left
    if isinstance(left, int):
        return right if key in {"index", "created", "timestamp"} else left + cast("int", right)
    msg = f"Additional kwargs key {key} already exists in left dict and value has unsupported type {type(left)}."
    raise TypeError(msg)


def merge_dicts(left: dict[str, Any], *others: dict[str, Any]) -> dict[str, Any]:
    """Merge dicts like upstream, but treat id/output_version/model_provider/model_name as idempotent strings."""
    merged = left.copy()
    for right in others:
        for right_k, right_v in right.items():
            if right_k not in merged or (right_v is not None and merged[right_k] is None):
                merged[right_k] = right_v
            elif right_v is None:
                continue
            else:
                merged[right_k] = _merge_value(right_k, merged[right_k], right_v)
    return merged


def apply() -> None:
    """Rebind the module-level merge_dicts name everywhere it was imported."""
    _merge_module.merge_dicts = merge_dicts  # ty: ignore[invalid-assignment]  # the patch replaces it on purpose
    for module in _REBIND_TARGETS:
        module.merge_dicts = merge_dicts


apply()
