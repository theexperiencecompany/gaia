"""Write GAIA's own app catalogues, and the page written for each app, into the integrations table.

The release step runs this once before the new version serves (scripts/post_deploy.py), and only
rows that changed are written. A user's connections, tools and skills name an app by its row, so
every app a release knows has one before anybody can add it.
"""

from collections.abc import Iterator
import json
from pathlib import Path

from app.config.app_logos import own_logo
from app.config.oauth_config import known_integrations
from app.constants.integrations import COMPOSIO_LOGO_URL, MANAGED_BY_COMPOSIO
from app.constants.public_pages import PublicPageDomain
from app.db.repositories.integrations import integration_repository
from app.models.integration_models import CatalogueApp
from app.models.oauth_models import IntegrationContent
from app.services.composio.app_details import app_details
from app.services.public_pages import invalidate_public_pages
from shared.py.wide_events import log

# One app a line, as [integration id, page]; split by the id's first two characters to keep files small.
_PAGES_DIR = Path(__file__).parents[2] / "config" / "app_pages"


def read_pages() -> dict[str, IntegrationContent]:
    """Return the page written for each app, by its id."""
    pages: dict[str, IntegrationContent] = {}
    for file in sorted(_PAGES_DIR.glob("*.jsonl")):
        with file.open("rb") as lines:
            for line in lines:
                integration_id, page = json.loads(line)
                pages[integration_id] = IntegrationContent.model_validate(page)
    return pages


def catalogue_apps() -> Iterator[CatalogueApp]:
    """Yield every app a user could have: the catalog, the MCP directory, then Composio's."""
    pages = read_pages()
    seen: set[str] = set()
    for integration in known_integrations():
        seen.add(integration.id)
        yield CatalogueApp(
            integration_id=integration.id,
            name=integration.name,
            description=integration.description,
            category=integration.category,
            managed_by=integration.managed_by,
            icon_url=integration.icon_url,
            content=pages.get(integration.id),
        )
    for slug, details in app_details().items():
        if slug not in seen:
            yield CatalogueApp(
                integration_id=slug,
                name=details.name,
                description=details.description,
                category=details.category,
                managed_by=MANAGED_BY_COMPOSIO,
                icon_url=own_logo(slug) or COMPOSIO_LOGO_URL.format(slug=slug),
                content=pages.get(slug),
            )


async def sync_catalogue() -> int:
    """Bring every app's row to what this release says; return how many rows that changed."""
    apps = list(catalogue_apps())
    written = await integration_repository.sync_platform(apps)
    if written:
        await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
    log.set_ns("catalogue_sync", apps=len(apps), written=written)
    return written
