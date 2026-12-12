"""Tracked-todo tool schemas never seed a clock time: a model copies an example's hour into the todo it makes."""

import json
import re

import pytest

from app.agents.tools.tracked_todo_tools import tools

# Regression: every email todo of Dec 10 was scheduled 09:00, the hour of the scheduled_at example.
_CLOCK_TIME_EXAMPLE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


@pytest.mark.parametrize("tool", tools, ids=lambda tool: tool.name)
def test_no_example_in_a_tool_schema_carries_a_fixed_clock_time(tool) -> None:
    schema = json.dumps(
        tool.args_schema.model_json_schema()
        if hasattr(tool.args_schema, "model_json_schema")
        else tool.args_schema
    )

    assert _CLOCK_TIME_EXAMPLE.findall(schema + (tool.description or "")) == []
