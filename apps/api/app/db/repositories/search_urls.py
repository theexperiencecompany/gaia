"""Repository for the search_urls table: the scraped URL-metadata cache, one row per url (UNIQUE).

Global, keyed by the business url. A read-through cache: a URL is looked up by its address, and a
miss is scraped elsewhere and stored once. The row id never surfaces above this boundary.
"""

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.content import SearchUrlRow
from app.models.search_models import SearchUrlDocument, SearchUrlUpdate


class SearchUrlsRepository(PostgresRepository[SearchUrlDocument, SearchUrlUpdate]):
    table = SearchUrlRow
    document_model = SearchUrlDocument
    update_model = SearchUrlUpdate
    blank_is_null = frozenset(("description",))
    uses_object_id = True
    identity_field = "url"

    async def get_by_url(self, url: str) -> SearchUrlDocument | None:
        """Return the cached metadata for url, or None."""
        return await self.get(url)

    async def store_if_absent(self, doc: SearchUrlDocument) -> None:
        """Cache a scraped url's metadata; a url another request cached first keeps that copy."""
        insert = self._insert_statement(doc)
        # pragma: no mutate start — the url primary key is the table's only unique key
        cache = insert.on_conflict_do_nothing(index_elements=[SearchUrlRow.url])
        # pragma: no mutate end
        await self._rowcount(cache)


search_url_repository = SearchUrlsRepository()
