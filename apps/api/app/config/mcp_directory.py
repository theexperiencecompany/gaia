"""The long tail of companies' own MCP servers, connected in one click like the MCP catalog's.

mcp_directory.jsonl holds one server a line, as [id, name, domain, category, description, url,
signs in]: first those of claude.com/marketplace, most used first, then those of chatgpt.com/plugins
and cursor.com/marketplace whose company's website is among the million most visited (2026-12-27).
GAIA's connect reached each one's sign-in page from its live address.
A server resolves everywhere by its id, but no catalog list, prompt or tool index holds it before a
user connects it: the marketplace pages and searches these on the server.
"""

import json
from pathlib import Path
from typing import NamedTuple

from app.config.mcp_catalog import MCP_CATALOG_IDS, McpServer
from app.constants.integrations import IntegrationCategory

_DIRECTORY_FILE = Path(__file__).parent / "mcp_directory.jsonl"


class DirectoryServer(NamedTuple):
    """One server, its category, and whether connecting it makes the user sign in."""

    server: McpServer
    category: IntegrationCategory
    requires_auth: bool


def _read_directory() -> tuple[DirectoryServer, ...]:
    servers: list[DirectoryServer] = []
    with _DIRECTORY_FILE.open(encoding="utf-8") as lines:
        for line in lines:
            server_id, name, domain, category, description, url, requires_auth = json.loads(line)
            servers.append(
                DirectoryServer(
                    McpServer(server_id, name, domain, description, url),
                    IntegrationCategory(category),
                    requires_auth,
                )
            )
    return tuple(servers)


MCP_DIRECTORY_SERVERS = _read_directory()

# Servers tool search points to only once a user has connected them.
INDEXED_ON_CONNECT_IDS = MCP_CATALOG_IDS | {entry.server.id for entry in MCP_DIRECTORY_SERVERS}
