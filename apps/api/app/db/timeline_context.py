"""Who and what a database write is for, handed to the timeline triggers with the write.

The cause is the key of the entry whose work is running: a message, a workflow run, a job. It is
bound where that work starts and travels with every job the work queues, like the analytics context.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
import json

from sqlalchemy import Executable, func, select

from app.constants.timeline import TIMELINE_SETTING, Who
from shared.py.analytics.catalog.attribution import Actor, Trigger
from shared.py.analytics.context import bound_analytics_context

_cause: ContextVar[str | None] = ContextVar("timeline_cause", default=None)

#: What the agent's own work is attributed to, by what started it.
_AGENT_WHO: dict[Trigger, Who] = {
    Trigger.INTERACTIVE: Who.GAIA,
    Trigger.SCHEDULE: Who.GAIA,
    Trigger.INTEGRATION_TRIGGER: Who.GAIA,
    Trigger.WEBHOOK: Who.APP,
    Trigger.SYSTEM: Who.SYSTEM,
}
_STARTED_BY: dict[Trigger, Who] = {
    Trigger.INTERACTIVE: Who.USER,
    Trigger.SCHEDULE: Who.SCHEDULE,
    Trigger.INTEGRATION_TRIGGER: Who.APP,
    Trigger.WEBHOOK: Who.APP,
    Trigger.SYSTEM: Who.SYSTEM,
}


def who_acted() -> Who:
    """Return who is making the change running now; SYSTEM outside every entry point."""
    context = bound_analytics_context()
    if context is None:
        return Who.SYSTEM
    match context.attribution.actor:
        case Actor.USER:
            return Who.USER
        case Actor.STAFF:
            return Who.STAFF
        case Actor.AGENT:
            return _AGENT_WHO[context.attribution.trigger]


def who_started() -> Who:
    """Return who set the work running now in motion, which for the agent's work is not the agent."""
    context = bound_analytics_context()
    return Who.SYSTEM if context is None else _STARTED_BY[context.attribution.trigger]


def current_cause() -> str | None:
    """Return the key of the entry whose work is running, or None."""
    return _cause.get()


@contextmanager
def caused_by(key: str | None) -> Generator[None]:
    """Attribute every change in the block, and every job it queues, to the entry with this key."""
    token = _cause.set(key)
    try:
        yield
    finally:
        _cause.reset(token)


def continue_as(key: str) -> None:
    """Attribute the rest of the running task to the entry with this key, which it just opened."""
    _cause.set(key)


def timeline_setting() -> Executable:
    """Return the statement that tells this transaction's triggers who acts and what caused it."""
    context = {"who": who_acted(), "started": who_started(), "cause": current_cause()}
    return select(func.set_config(TIMELINE_SETTING, json.dumps(context), True))
