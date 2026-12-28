"""The web server's cached public pages, which the API clears when their data changes."""

from enum import StrEnum

from app.constants.cache import SIX_HOUR_TTL


class PublicPageDomain(StrEnum):
    """Data a cached public page shows, as a key of the web app's PUBLIC_PAGE_ROUTES.

    That map (apps/web/src/lib/publicPages.ts) owns which pages each value clears;
    the web server answers 400 to a value it has no entry for.
    """

    INTEGRATIONS = "integrations"
    WORKFLOWS = "workflows"


#: Redis key prefix of every answer the API caches for a domain's public pages; one change clears them all.
PUBLIC_CACHE_PREFIXES: dict[PublicPageDomain, str] = {
    PublicPageDomain.INTEGRATIONS: "marketplace",
    PublicPageDomain.WORKFLOWS: "workflows:public",
}
COMMUNITY_INTEGRATIONS_CACHE_PREFIX = (
    f"{PUBLIC_CACHE_PREFIXES[PublicPageDomain.INTEGRATIONS]}:community"
)
MARKETPLACE_PAGE_CACHE_PREFIX = f"{PUBLIC_CACHE_PREFIXES[PublicPageDomain.INTEGRATIONS]}:page"
WRITTEN_PAGES_CACHE_KEY = f"{PUBLIC_CACHE_PREFIXES[PublicPageDomain.INTEGRATIONS]}:written_pages"
COMMUNITY_WORKFLOWS_CACHE_PREFIX = f"{PUBLIC_CACHE_PREFIXES[PublicPageDomain.WORKFLOWS]}:community"
RELATED_WORKFLOWS_CACHE_PREFIX = f"{PUBLIC_CACHE_PREFIXES[PublicPageDomain.WORKFLOWS]}:related"
PUBLIC_STEP_CATEGORIES_CACHE_KEY = (
    f"{PUBLIC_CACHE_PREFIXES[PublicPageDomain.WORKFLOWS]}:step_categories"
)
#: Every deploy empties the web server's page cache, and a crawl then asks for all ~3,000 pages:
#: the answers outlive a deploy, so those renders read Redis instead of Postgres.
PUBLIC_PAGE_CACHE_TTL = SIX_HOUR_TTL

#: The web server's route handler (apps/web/src/app/api/public-pages/revalidate/route.ts).
PUBLIC_PAGES_REVALIDATE_PATH = "/api/public-pages/revalidate"
#: Per attempt. The publisher's request waits on it, since their browser opens the page next.
PUBLIC_PAGES_REVALIDATE_TIMEOUT_SECONDS = 3.0
PUBLIC_PAGES_REVALIDATE_ATTEMPTS = 3
PUBLIC_PAGES_REVALIDATE_RETRY_WAIT_SECONDS = 0.3
