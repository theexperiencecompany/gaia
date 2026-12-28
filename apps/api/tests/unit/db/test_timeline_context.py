"""Who acts, who set it in motion and what caused it, as each write tells the triggers."""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

from app.constants.timeline import Who
from app.db.timeline_context import (
    caused_by,
    continue_as,
    current_cause,
    timeline_setting,
    who_acted,
    who_started,
)
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import AnalyticsContext, analytics_context


def _acting(actor: Actor, trigger: Trigger) -> AnalyticsContext:
    return AnalyticsContext(
        attribution=Attribution(actor=actor, trigger=trigger, surface=EntrySurface.WEB)
    )


@pytest.mark.parametrize(
    ("actor", "trigger", "acted", "started"),
    [
        (Actor.USER, Trigger.INTERACTIVE, Who.USER, Who.USER),
        (Actor.STAFF, Trigger.INTERACTIVE, Who.STAFF, Who.USER),
        (Actor.AGENT, Trigger.INTERACTIVE, Who.GAIA, Who.USER),
        (Actor.AGENT, Trigger.SCHEDULE, Who.GAIA, Who.SCHEDULE),
        (Actor.AGENT, Trigger.INTEGRATION_TRIGGER, Who.GAIA, Who.APP),
        (Actor.AGENT, Trigger.WEBHOOK, Who.APP, Who.APP),
        (Actor.AGENT, Trigger.SYSTEM, Who.SYSTEM, Who.SYSTEM),
    ],
)
def test_who_acts_is_not_always_who_set_it_in_motion(
    actor: Actor, trigger: Trigger, acted: Who, started: Who
) -> None:
    with analytics_context(_acting(actor, trigger)):
        assert (who_acted(), who_started()) == (acted, started)


def test_outside_every_entry_point_it_is_the_system() -> None:
    with patch("app.db.timeline_context.bound_analytics_context", return_value=None):
        assert (who_acted(), who_started()) == (Who.SYSTEM, Who.SYSTEM)


def test_a_write_carries_all_three_for_its_own_transaction_only() -> None:
    with analytics_context(_acting(Actor.AGENT, Trigger.SCHEDULE)), caused_by("workflow.ran:1"):
        setting = timeline_setting()
    assert isinstance(setting, Select)
    compiled = setting.compile(dialect=postgresql.dialect())
    name, context, for_this_transaction = compiled.params.values()
    assert (name, for_this_transaction) == ("gaia.timeline", True)
    assert json.loads(context) == {"who": "gaia", "started": "schedule", "cause": "workflow.ran:1"}


def test_a_cause_ends_with_its_block_and_what_was_opened_inside_takes_over() -> None:
    with caused_by("log:m1"):
        continue_as("todo.ran:1")
        assert current_cause() == "todo.ran:1"
        with caused_by(None):
            assert current_cause() is None
        assert current_cause() == "todo.ran:1"
    assert current_cause() is None
