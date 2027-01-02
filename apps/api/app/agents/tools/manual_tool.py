"""The ``read_manual`` tool — read GAIA's own operating manual from memory.

Unlike ``read`` / ``bash`` (which execute inside the E2B sandbox and therefore
pay a microVM spin-up/resume), this returns app-owned manual content directly
from the API process — no sandbox involved. Use it for GAIA's own docs; reserve
``read`` for the user's actual files and code.
"""

from __future__ import annotations

from langchain_core.tools import tool

from app.agents.workspace.operational_docs import ManualTopic, get_manual, manual_index_text
from shared.py.wide_events import log


@tool
async def read_manual(topic: ManualTopic) -> str:
    """Read one topic of GAIA's own operating manual (no sandbox spin-up).

    How GAIA works, or how to do a self-management task. Topics: account, integrations,
    tracked-todos, user-todos, goals, reminders, sessions-and-artifacts, notifications,
    workflows, memory, skills, documents, billing, approvals, browser, and device-setup (connect the
    user's own machine with the gaia bridge CLI, and use a connected device). An unknown topic
    returns the list with what each one covers.
    """
    doc = get_manual(topic)
    if doc is None:
        log.set(tool={"name": "read_manual", "topic": topic, "found": False})
        return f"Unknown manual topic: {topic!r}.\n\n{manual_index_text()}"
    log.set(tool={"name": "read_manual", "topic": doc.name, "found": True})
    return doc.body


tools = [read_manual]
