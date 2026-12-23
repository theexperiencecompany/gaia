"""The template search the chat agent runs itself, without handing the question to the executor."""

from typing import Annotated, Final

from langchain_core.tools import tool

from app.config.settings import settings
from app.db.repositories.task_templates import task_template_repository
from app.helpers.integration_helpers import build_search_patterns, one_line
from app.services.tasks.templates import shown
from shared.py.wide_events import log

# Five is what a chat reply can carry; the model picks one rather than listing them all.
_FOUND_MAX: Final = 5


@tool
async def search_task_templates(
    query: Annotated[str, "The outcome they want: 'weekly investor update', 'triage my inbox'"],
) -> dict[str, object]:
    """Find a ready-made task they can copy: "do you have a template for standup notes?", "what can I start from?".

    Each has its own page to copy it from; explore_url lists them all. When none fits, offer to
    make the task from what they describe instead.
    """
    explore_url = f"{settings.FRONTEND_URL.rstrip('/')}/workflows"
    found = await shown(
        await task_template_repository.matching(build_search_patterns(query), limit=_FOUND_MAX)
    )
    log.set(tool={"name": "search_task_templates", "result_count": len(found)})
    return {
        "templates": [
            {
                "title": template.title,
                "summary": one_line(template.summary),
                "apps": [app.name for app in template.apps],
                "url": f"{settings.FRONTEND_URL.rstrip('/')}/use-cases/{template.slug}",
            }
            for template in found
        ],
        "explore_url": explore_url,
    }
