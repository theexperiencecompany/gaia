"""The tool half of the catalog: builtin tools, MCP subagent pointers and integration tool spaces."""

from collections.abc import Sequence
from typing import Protocol

from langgraph.store.base import PutOp

from app.agents.core.subagents.registry import all_subagents
from app.agents.tools.core.registry import ToolRegistry
from app.config.mcp_directory import INDEXED_ON_CONNECT_IDS
from app.constants.catalog import SUBAGENTS_NAMESPACE
from app.constants.log_tags import LogTag
from app.db.vector.catalog_seed import seed_catalog
from app.db.vector.catalog_store import CatalogStore, DocKey, get_catalog_store, namespace_of
from app.helpers.namespace_utils import derive_integration_namespace
from shared.py.wide_events import log

# Builtin and OAuth subagents are keyed "subagent:<id>"; custom MCP subagents (device servers,
# custom remote MCP) are keyed by integration id and registered when the user connects.
_BUILTIN_SUBAGENT_PREFIX = "subagent:"


class IndexableTool(Protocol):
    """The only surface indexing reads off a tool: its name and description.

    A Protocol rather than BaseTool because the provider-catalog warmup indexes
    a two-slot stand-in, which avoids materializing ~1.6k StructuredTools just to
    embed their descriptions.
    """

    name: str
    description: str


def _tool_doc(namespace: str, name: str, description: str) -> PutOp:
    return PutOp(
        namespace=(namespace,), key=name, value={"description": description}, index=["description"]
    )


def _builtin_tool_docs(registry: ToolRegistry) -> list[PutOp]:
    """One document per registered tool, in the namespace of the category that holds it."""
    docs: list[PutOp] = []
    for name, tool in registry.get_tool_dict().items():
        category = registry.get_category(name=registry.get_category_of_tool(tool.name))
        if category:
            docs.append(_tool_doc(category.space, name, tool.description))
    return docs


def _subagent_pointer_docs() -> list[PutOp]:
    """One pointer document per hand-written MCP integration; the MCP catalog's are indexed on connect.

    Their tools are issued per user in namespaces discovery never enters, so the
    pointer is the only way the model learns the id to activate. Provider and
    builtin integrations surface as their own tools.
    """
    docs: list[PutOp] = []
    for subagent in all_subagents():
        if subagent.managed_by != "mcp" or subagent.id in INDEXED_ON_CONNECT_IDS:
            continue
        config = subagent.config
        name = subagent.name
        description = (
            f"{name} ({subagent.short_name or subagent.id}). "
            f"{name} specializes in {config.domain}. "
            f"Use {name} for: {config.use_cases}. "
            f"{name} capabilities: {config.capabilities}"
        )
        docs.append(
            PutOp(
                namespace=(SUBAGENTS_NAMESPACE,),
                key=f"{_BUILTIN_SUBAGENT_PREFIX}{subagent.id}",
                value={
                    "description": description,
                    "source": "mcp",
                    "name": name,
                    "integration_id": subagent.id,
                },
                index=["description"],
            )
        )
    return docs


def is_dynamic_subagent(doc: DocKey) -> bool:
    """Whether a document is a custom MCP pointer that connect and disconnect own, not the boot seed."""
    namespace, key = doc
    return namespace == SUBAGENTS_NAMESPACE and not key.startswith(_BUILTIN_SUBAGENT_PREFIX)


async def seed_tool_catalog(store: CatalogStore, registry: ToolRegistry) -> None:
    """Sync the builtin tools and subagent pointers; other namespaces are not this seed's."""
    docs = [*_builtin_tool_docs(registry), *_subagent_pointer_docs()]
    await seed_catalog(
        store,
        docs,
        namespaces={namespace_of(doc.namespace) for doc in docs},
        lock_name="builtin",
        keep=is_dynamic_subagent,
    )


async def index_tools_to_store(tools_with_space: Sequence[tuple[IndexableTool, str]]) -> None:
    """Sync one namespace's tools into the catalog; tools missing from the list are removed."""
    if not tools_with_space:
        log.warning(f"{LogTag.VECTOR} index_tools_to_store called with no tools; nothing indexed")
        return
    namespaces = {space for _, space in tools_with_space}
    if len(namespaces) > 1:
        raise ValueError(
            f"index_tools_to_store takes one namespace per call, got {sorted(namespaces)}"
        )
    (namespace,) = namespaces
    docs = [_tool_doc(namespace, tool.name, tool.description) for tool, _ in tools_with_space]
    await seed_catalog(
        await get_catalog_store(),
        docs,
        namespaces=[namespace],
        lock_name=namespace,
        keep=is_dynamic_subagent,
    )


async def cleanup_integration_catalog(integration_id: str, server_url: str) -> None:
    """Remove a custom integration's subagent pointer and indexed tools."""
    store = await get_catalog_store()
    await store.adelete((SUBAGENTS_NAMESPACE,), integration_id)
    namespace = derive_integration_namespace(integration_id, server_url, is_custom=True)
    deleted = await store.delete_namespace(namespace)
    log.info(
        f"{LogTag.VECTOR} removed integration from the catalog",
        integration_id=integration_id,
        namespace=namespace,
        deleted_count=deleted,
    )
