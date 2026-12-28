"""The MCP directory: resolved like the catalog, but in no list, prompt or index before it is connected."""

from collections import Counter
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import pytest

from app.agents.core.subagents.registry import get_subagent_by_id, providers_named_in
from app.agents.prompts.subagent_prompts import mcp_server_system_prompt
from app.config import mcp_directory
from app.config.mcp_catalog import McpServer
from app.config.mcp_directory import DirectoryServer
from app.config.oauth_config import (
    MCP_DIRECTORY,
    _mcp_server_integration,
    all_integrations,
    get_integration_by_id,
    known_integrations,
)
from app.constants.integrations import IntegrationCategory
from app.db.vector.tool_catalog import _subagent_pointer_docs
from app.models.mcp_config import MCPConfig, SubAgentConfig
from app.models.oauth_models import OAuthIntegration

_IDS = {integration.id for integration in MCP_DIRECTORY}
# What a marketplace card fits without wrapping twice.
_DESCRIPTION_MAX_CHARS = 90
ACME = McpServer("acme-mcp", "Acmé", "acme.dev", "Find orders", "https://mcp.acme.dev/mcp")


def test_a_line_of_the_file_is_one_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "servers.jsonl"
    line = [ACME.id, ACME.name, ACME.domain, "sales", ACME.description, ACME.url, False]
    file.write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setattr(mcp_directory, "_DIRECTORY_FILE", file)

    assert mcp_directory._read_directory() == (
        DirectoryServer(ACME, IntegrationCategory.SALES, False),
    )


def test_a_server_becomes_an_integration_with_its_own_subagent() -> None:
    assert _mcp_server_integration(ACME, IntegrationCategory.SALES) == OAuthIntegration(
        id="acme-mcp",
        name="Acmé",
        description="Find orders",
        category="sales",
        provider="acme-mcp",
        provider_domain="acme.dev",
        managed_by="mcp",
        icon_url="https://www.google.com/s2/favicons?domain=acme.dev&sz=256",
        origin="code",
        mcp_config=MCPConfig(server_url="https://mcp.acme.dev/mcp", requires_auth=True),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name="acme-mcp_agent",
            tool_space="acme-mcp",
            domain="Acmé",
            capabilities="searching and reading what is in Acmé. Find orders",
            use_cases="working with Acmé",
            system_prompt=mcp_server_system_prompt("Acmé", "Find orders"),
        ),
    )
    drawn = _mcp_server_integration(
        ACME._replace(id="alfredcamera-mcp"), IntegrationCategory.SALES, origin="directory"
    )
    assert drawn.origin == "directory"
    assert drawn.icon_url == "/images/apps/alfredcamera-mcp.webp"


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
