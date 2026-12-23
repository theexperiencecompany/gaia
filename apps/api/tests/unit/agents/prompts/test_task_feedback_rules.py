"""Where the user's feedback on a task is kept is written once and read in every place that teaches it."""

from pathlib import Path

import pytest

import app
from app.agents.prompts import task_agent_prompts
from app.agents.workspace import tasks_manual

pytestmark = pytest.mark.unit

TASK_TRACKING_SKILL = (
    Path(app.__file__).parent / "agents/skills/builtin/gaia-task-tracking/SKILL.md"
)


def test_the_executor_prompt_and_the_manual_carry_the_one_rule() -> None:
    rule = task_agent_prompts.TASK_FEEDBACK_RULES

    assert rule in task_agent_prompts.TASKS_SYSTEM_PROMPT
    assert rule in tasks_manual.TASKS_DOC


@pytest.mark.regression
def test_the_task_tracking_skill_points_to_the_rule_instead_of_restating_it() -> None:
    """Regression: three hand-kept copies of this rule had to be edited in step and could drift."""
    skill = TASK_TRACKING_SKILL.read_text()

    assert "THE USER'S FEEDBACK ON A TASK" in skill
    assert "| Feedback | Where it goes |" not in skill
    assert "update_user_instructions" not in skill


@pytest.mark.regression
def test_a_standing_rule_is_only_ever_the_users_own_words() -> None:
    """Regression: a run's own "don't create parallel pending requests" sat in Standing rules as the user's."""
    rule = " ".join(task_agent_prompts.TASK_FEEDBACK_RULES.split())

    assert "A Standing rule is only ever what the user said, in their words" in rule
    assert "never a conclusion, safeguard or policy of your own" in rule
    assert "A background run cannot change Standing rules at all." in rule
