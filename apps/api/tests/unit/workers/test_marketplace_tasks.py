from unittest.mock import AsyncMock, patch

import pytest

from app.workers.tasks.marketplace_tasks import review_published_integration


@pytest.mark.parametrize(
    ("problems", "said"), [(["spam", "misleading"], "abc: spam, misleading"), ([], "abc: passed")]
)
async def test_the_job_reviews_the_integration_and_reports_what_it_found(
    problems: list[str], said: str
) -> None:
    with patch(
        "app.workers.tasks.marketplace_tasks.review_published", AsyncMock(return_value=problems)
    ) as review:
        assert await review_published_integration({}, "abc") == said

    review.assert_awaited_once_with("abc")
