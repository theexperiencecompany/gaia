"""LinkReportsRepository on real Postgres: one report per reporter per link, gone with its link."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.link_reports import LinkReportsRepository
from app.db.repositories.short_links import short_link_repository
from app.models.short_link_models import (
    LinkReport,
    RecordTarget,
    ReportReason,
    ShortLink,
    ShortLinkTargetType,
)

OWNER = "6812f0b3c9a14e2b7d5a91cc"
#: Each link's slug and the id of the owner's task it shares.
LINKS = {"s1": "6812f0b3c9a14e2b7d5a9101", "s2": "6812f0b3c9a14e2b7d5a9102"}

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser, pg_engine: AsyncEngine) -> LinkReportsRepository:
    """Return the repository with links s1 and s2 to report."""
    await make_user(OWNER)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO tasks (id, user_id, title, assignee) VALUES (:id, :user_id, 't', 'gaia')"
            ),
            [{"id": task_id, "user_id": OWNER} for task_id in LINKS.values()],
        )
    for slug, task_id in LINKS.items():
        await short_link_repository.create(
            ShortLink(
                slug=slug,
                user_id=OWNER,
                target=RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=task_id),
            )
        )
    return LinkReportsRepository()


def _report(
    slug: str, reporter_key: str, *, signed_in: bool = True, trusted: bool = False
) -> LinkReport:
    return LinkReport(
        slug=slug,
        reason=ReportReason.PHISHING,
        reporter_key=reporter_key,
        signed_in=signed_in,
        trusted=trusted,
    )


async def test_a_reporter_counts_once_per_link(repo: LinkReportsRepository) -> None:
    assert await repo.add(_report("s1", "user-a")) is True

    assert await repo.add(_report("s1", "user-a")) is False
    assert await repo.signed_in_reporters("s1") == 1
    assert await repo.add(_report("s2", "user-a")) is True


async def test_only_signed_in_reporters_of_that_link_are_counted(
    repo: LinkReportsRepository,
) -> None:
    await repo.add(_report("s1", "user-a"))
    await repo.add(_report("s1", "user-b"))
    await repo.add(_report("s1", "address-hash", signed_in=False))
    await repo.add(_report("s2", "user-c"))

    assert await repo.signed_in_reporters("s1") == 2
    assert await repo.signed_in_reporters("unreported") == 0


async def test_only_trusted_reporters_of_that_link_are_counted_as_trusted(
    repo: LinkReportsRepository,
) -> None:
    await repo.add(_report("s1", "user-a", trusted=True))
    await repo.add(_report("s1", "user-c", trusted=True))
    await repo.add(_report("s1", "user-b"))
    await repo.add(_report("s2", "user-d", trusted=True))

    assert await repo.trusted_reporters("s1") == 2


async def test_deleting_a_reporter_takes_only_their_reports(repo: LinkReportsRepository) -> None:
    await repo.add(_report("s1", "user-a"))
    await repo.add(_report("s2", "user-a"))
    await repo.add(_report("s1", "user-b"))

    assert await repo.delete_by_reporter("user-a") == 2
    assert await repo.signed_in_reporters("s1") == 1


async def test_deleting_a_link_takes_its_reports(repo: LinkReportsRepository) -> None:
    await repo.add(_report("s1", "user-a"))

    assert await short_link_repository.delete("s1", user_id=OWNER)
    assert await repo.signed_in_reporters("s1") == 0
