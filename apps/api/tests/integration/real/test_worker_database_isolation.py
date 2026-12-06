"""A row one service test leaves in its xdist worker's database never reaches the next test there."""

import pytest

from tests.integration.real.db_fixtures import worker_database

pytestmark = pytest.mark.service


async def test_a_row_a_test_leaves_is_gone_before_the_next_test_on_its_worker(
    mongodb_url: str,
) -> None:
    """Run 47614811333: the file-type migration's legacy row failed the vector catch-up's sweep."""
    async with worker_database(mongodb_url) as db:
        await db["files"].insert_one({"file_id": "legacy", "content_type": "image/png"})

    async with worker_database(mongodb_url) as db:
        assert await db["files"].count_documents({}) == 0
