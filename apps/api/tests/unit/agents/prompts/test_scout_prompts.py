"""The learn prompt: the five questions, and no example kind the model could copy as the app's own."""

from app.agents.prompts.scout_prompts import SCOUT_LEARN_PROMPT
from app.models.scout_models import LearnQuestion, Signal


def test_the_learn_is_asked_every_one_of_the_five_questions() -> None:
    for question in LearnQuestion:
        assert f"- {question.value}:" in SCOUT_LEARN_PROMPT


def test_no_example_kind_reaches_the_learn() -> None:
    """Personal Todoist tasks came back as "issue assigned to you", the prompt's own example."""
    assert "issue assigned to you" not in SCOUT_LEARN_PROMPT
    assert "assigned to you" not in (Signal.model_fields["kind"].description or "")


def test_the_users_own_output_is_never_news() -> None:
    assert "Never the user's own output" in SCOUT_LEARN_PROMPT
