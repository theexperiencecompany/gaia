"""GAIA's own words for Composio's apps, whose names, categories and descriptions are often wrong.

app_details.jsonl holds one app a line, as [slug, name, category, description]. Composio adds apps
between edits: one the file does not hold keeps what Composio says.
"""

from functools import cache
import json
from pathlib import Path
from typing import NamedTuple

from app.constants.integrations import IntegrationCategory

_DETAILS_FILE = Path(__file__).parent / "app_details.jsonl"


class AppDetails(NamedTuple):
    """How the marketplace names, files and describes one app."""

    name: str
    category: IntegrationCategory
    description: str


@cache
def app_details() -> dict[str, AppDetails]:
    """Return every app GAIA describes itself, by Composio's slug."""
    details: dict[str, AppDetails] = {}
    with _DETAILS_FILE.open(encoding="utf-8") as lines:
        for line in lines:
            slug, name, category, description = json.loads(line)
            details[slug] = AppDetails(name, IntegrationCategory(category), description)
    return details
