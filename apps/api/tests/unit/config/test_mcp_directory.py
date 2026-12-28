"""The MCP directory: resolved like the catalog, but in no list, prompt or index before it is connected."""

from collections import Counter
import re
from urllib.parse import urlsplit

from app.agents.core.subagents.registry import get_subagent_by_id, providers_named_in
from app.config.oauth_config import (
    MCP_DIRECTORY,
    all_integrations,
    get_integration_by_id,
    known_integrations,
)
from app.db.vector.tool_catalog import _subagent_pointer_docs

_IDS = {integration.id for integration in MCP_DIRECTORY}
# What a marketplace card fits without wrapping twice.
_DESCRIPTION_MAX_CHARS = 90


def test_every_server_is_a_distinct_safe_integration_that_resolves() -> None:
    assert len(MCP_DIRECTORY) > 100
    assert [i for i, n in Counter(i.id for i in known_integrations()).items() if n > 1] == []
    for server in MCP_DIRECTORY:
        assert server.id.endswith("-mcp"), server.id
        assert server.mcp_config is not None
        assert urlsplit(server.mcp_config.server_url).scheme == "https", server.id
        assert 0 < len(server.description) <= _DESCRIPTION_MAX_CHARS, server.id
    assert get_integration_by_id(MCP_DIRECTORY[0].id) is MCP_DIRECTORY[0]
    assert get_subagent_by_id(MCP_DIRECTORY[0].id) is not None


def test_no_address_carries_a_credential() -> None:
    """Regression: a directory published a server whose address held the token it gave ChatGPT."""
    urls = [i.mcp_config.server_url for i in MCP_DIRECTORY if i.mcp_config]

    assert [url for url in urls if re.search(r"(token|key|secret|auth)=|/[0-9a-f]{24,}", url)] == []


def test_no_server_repeats_one_the_catalog_already_has() -> None:
    names = {i.name.lower() for i in all_integrations()}
    urls = {i.mcp_config.server_url for i in all_integrations() if i.mcp_config}

    assert {i.name.lower() for i in MCP_DIRECTORY} & names == set()
    assert {i.mcp_config.server_url for i in MCP_DIRECTORY if i.mcp_config} & urls == set()


def test_no_server_reaches_a_list_or_tool_search_before_someone_connects_it() -> None:
    pointed_to = {str(doc.value["integration_id"]) for doc in _subagent_pointer_docs() if doc.value}

    assert {i.id for i in all_integrations()} & _IDS == set()
    assert pointed_to & _IDS == set()


def test_an_ordinary_word_never_reads_as_a_directory_server() -> None:
    named = {
        subagent.id
        for server in MCP_DIRECTORY
        for subagent in providers_named_in(f"please {server.name.lower()} this for me")
    }

    assert named & _IDS == set()
