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
    unknown_kinds,
)
from app.templates.docstrings.timeline_tool_docs import TIMELINE
from shared.py.wide_events import log

_PROBLEMS = "problems"


@tool
@with_doc(TIMELINE)
async def timeline(
    config: RunnableConfig,
    since: Annotated[
        str | None, "2h, 3d, 1w, or a local date or time; default 1d, kept 90d"
    ] = None,
    what: Annotated[
        list[str] | None, "Kinds as shown (workflow.ran), or workflow.*; a wrong one lists them"
    ] = None,
    on: Annotated[str | None, "Its id or part of its name"] = None,
    result: Annotated[
        Result | Literal["problems"] | None,
        "problems: every one that let them down",
    ] = None,
    why: Annotated[str | None, "A reason as shown"] = None,
    entry: Annotated[int | None, "Open one (e512 is 512) with its chain"] = None,
    count: Annotated[bool, "How many, not which"] = False,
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
        reason = Why(why) if why else None
    except UnreadableTimeError as error:
        return str(error)
    except ValueError:
        return f"No reason is called {why}. They are: {', '.join(Why)}."
    if (unknown := unknown_kinds(what or ())) is not None:
        return unknown
    if not (what or on or result or reason or count):
        return await overview(user_id, moment, zone)
    asked = TimelineFilter(
        since=moment, what=tuple(what or ()), on=on, results=_results(result), why=reason
    )
    return await (counted if count else listed)(user_id, asked, zone)


def _results(asked: str | None) -> tuple[Result, ...]:
    if asked == _PROBLEMS:
        return tuple(sorted(PROBLEM_RESULTS))
    return (Result(asked),) if asked else ()


tools = [timeline]
