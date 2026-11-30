"""Discovery tools the comms agent runs itself, without the executor.

"Is there a ready-made workflow for X?" used to cost a round trip through
``call_executor``. It is a read-only catalogue lookup with no side effects, so
putting it on the front door does not breach the "delegate every real ask"
rule. The integration catalogue lookup, ``find_integrations``, is likewise
bound to comms (see ``integration_tool``); connecting an integration is not a
lookup -- that goes to the executor, whose ``connect_integration`` tool and
integration checker are the one card source.
"""

from typing import Annotated, NotRequired, TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.db.repositories.workflows import workflow_repository
from app.decorators import with_doc
from app.helpers.integration_helpers import build_search_patterns, one_line
from app.templates.docstrings.discovery_tool_docs import (
    SEARCH_PUBLIC_WORKFLOWS,
)
from shared.py.wide_events import log

# Five is what a chat reply can carry without turning into a catalogue dump; the
# model picks one rather than listing everything it found.
MAX_DISCOVERY_RESULTS = 5


class PublicWorkflowMatch(TypedDict):
    """One public workflow template the user could add from the explore page."""

    title: str
    description: str
    source_integration: str | None
    slug: str | None


class PublicWorkflowSearch(TypedDict):
    """What search_public_workflows hands the model; the explore page is always linked."""

    query: str
    explore_url: str
    workflows: NotRequired[list[PublicWorkflowMatch]]
    error: NotRequired[str]


@tool
@with_doc(SEARCH_PUBLIC_WORKFLOWS)
async def search_public_workflows(
    config: RunnableConfig,  # noqa: ARG001 -- tool contract; the catalogue is public
    query: Annotated[
        str,
        "The outcome the user wants a template for, e.g. 'weekly investor "
        "update', 'morning briefing', 'triage my inbox'.",
    ],
) -> PublicWorkflowSearch:
    """Search the featured and community public workflow templates."""
    explore_url = f"{settings.FRONTEND_URL.rstrip('/')}/workflows"
    try:
        log.set(tool={"name": "search_public_workflows", "action": "search"})
        rows = await workflow_repository.find_public_matching(
            build_search_patterns(query), limit=MAX_DISCOVERY_RESULTS
        )
        matches: list[PublicWorkflowMatch] = [
            {
                "title": row.title,
                "description": one_line(row.description),
                "source_integration": row.source_integration,
                "slug": row.slug,
            }
            for row in rows
        ]
        log.set_ns("tool", result_count=len(matches))
        return {"workflows": matches, "query": query, "explore_url": explore_url}

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error searching public workflows", error_type=type(e).__name__)
        return {
            "error": f"Could not search public workflows: {e!s}",
            "query": query,
            "explore_url": explore_url,
        }
