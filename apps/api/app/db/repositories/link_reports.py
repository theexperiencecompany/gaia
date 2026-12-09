"""Repository for the link_reports table: who reported which heygaia.link, once each (UNIQUE (slug, reporter_key))."""

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.content import LinkReportRow
from app.models.short_link_models import LinkReport, LinkReportUpdate


class LinkReportsRepository(PostgresRepository[LinkReport, LinkReportUpdate]):
    table = LinkReportRow
    document_model = LinkReport
    update_model = LinkReportUpdate
    uses_object_id = True

    async def add(self, report: LinkReport) -> bool:
        """Record a report; False when this reporter already reported this link."""
        # pragma: no mutate start — (slug, reporter_key) is the only key a fresh id can conflict on
        statement = self._insert_statement(report).on_conflict_do_nothing(
            index_elements=[LinkReportRow.slug, LinkReportRow.reporter_key]
        )
        # pragma: no mutate end
        return await self._rowcount(statement) > 0

    async def signed_in_reporters(self, slug: str) -> int:
        """Count the signed-in viewers who reported the link."""
        return await self._count(LinkReportRow.slug == slug, LinkReportRow.signed_in.is_(True))

    async def trusted_reporters(self, slug: str) -> int:
        """Count the reporters whose accounts are old enough to count toward suspension."""
        return await self._count(LinkReportRow.slug == slug, LinkReportRow.trusted.is_(True))

    async def delete_by_reporter(self, reporter_key: str) -> int:
        """Delete every report one reporter filed (account erasure); returns the count."""
        return await self._delete_where(LinkReportRow.reporter_key == reporter_key)


link_report_repository = LinkReportsRepository()
