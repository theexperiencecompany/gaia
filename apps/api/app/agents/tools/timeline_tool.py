"""The tool GAIA reads a user's timeline with: what happened, why, and what caused it."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.constants.timeline import PROBLEM_RESULTS, Result, Why
from app.decorators import with_doc
from app.memory.user_time import resolve_user_timezone
from app.models.agent_config import read_agent_configurable
from app.services.timeline.reader import (
    TimelineFilter,
    UnreadableTimeError,
    chain,
    counted,
    listed,
    overview,
    since_when,
)
from app.templates.docstrings.timeline_tool_docs import TIMELINE
from shared.py.wide_events import log

_PROBLEMS = "problems"


@tool
@with_doc(TIMELINE)
async def timeline(
    config: RunnableConfig,
    since: Annotated[
        str | None, "How far back: 2h, 3d, 1w, or a local date or time. Default 1d; kept 90 days"
    ] = None,
    what: Annotated[
        list[str] | None, "Kinds to keep: workflow.ran, message.sent, app.changed, or workflow.*"
    ] = None,
    on: Annotated[str | None, "The thing's id, or part of its name"] = None,
    result: Annotated[
        Result | Literal["problems"] | None,
        "Keep one result; problems is every one that let them down",
    ] = None,
    why: Annotated[Why | None, "Keep one reason"] = None,
    entry: Annotated[int | None, "Show this entry (e512 is 512) with everything around it"] = None,
    count: Annotated[bool, "Count instead of listing"] = False,
) -> str:
    # The reader is always the user the run is for: there is no argument to ask for anyone else.
    user_id = read_agent_configurable(config).user_id
    if not user_id:
        return "No user is behind this run, so there is no timeline to read."
    zone = await resolve_user_timezone(user_id)
    log.set(tool={"name": "timeline"}, timeline={"by_entry": entry is not None, "count": count})
    if entry is not None:
        return await chain(user_id, entry, zone)
    try:
        moment = since_when(since, zone, datetime.now(UTC))
    except UnreadableTimeError as error:
        return str(error)
    if not (what or on or result or why or count):
        return await overview(user_id, moment, zone)
    results = (
        tuple(sorted(PROBLEM_RESULTS))
        if result == _PROBLEMS
        else (Result(result),)
        if result
        else ()
    )
    asked = TimelineFilter(since=moment, what=tuple(what or ()), on=on, results=results, why=why)
    return await (counted if count else listed)(user_id, asked, zone)


tools = [timeline]
