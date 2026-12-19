"""Decide whether page JavaScript the gate held is a harmless page change or a final step.

The host's gate refuses JavaScript that changes the page (needs_check). A harmless change
is permitted on the host and runs; a final step stops the cell until the user approves it
through browser_submit.
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, silent_metered_config
from app.agents.prompts.browser_prompts import PAGE_CHANGE_CHECK
from app.browser_host.wire import RefusalInfo
from app.constants.browser import (
    BROWSER_PAGE_CHECK_LABEL,
    BROWSER_PAGE_CHECK_TIMEOUT_SECONDS,
    IrreversibleKind,
)
from app.constants.llm import ModelUse


class PageCheck(BaseModel):
    """The check's answer."""

    #: The final step running it takes; None for a harmless page change.
    final: IrreversibleKind | None
    summary: str


async def check_page_change(user_id: str, refusal: RefusalInfo) -> PageCheck:
    """Ask the judge model what the held JavaScript does on refusal's page."""
    return await ainvoke_structured(
        PageCheck,
        [
            SystemMessage(content=PAGE_CHANGE_CHECK),
            HumanMessage(
                content=f"<page>{refusal.url}</page>\n<held_because>{refusal.summary}</held_because>\n"
                f"<javascript>\n{refusal.code}\n</javascript>"
            ),
        ],
        label=BROWSER_PAGE_CHECK_LABEL,
        config=silent_metered_config(user_id),
        options=StructuredCallOptions(
            use=ModelUse.JUDGE, timeout=BROWSER_PAGE_CHECK_TIMEOUT_SECONDS, schema_held=True
        ),
    )
