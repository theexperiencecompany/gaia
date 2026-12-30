"""Review published integrations again, off the change that made it due."""

from app.services.integrations.publish_service import review_published
from app.workers.task_envelope import ArqJobContext


async def review_published_integration(_ctx: ArqJobContext, integration_id: str) -> str:
    """Take the integration out of the marketplace if what it says now fails the review."""
    problems = await review_published(integration_id)
    return f"{integration_id}: {', '.join(problems) or 'passed'}"
