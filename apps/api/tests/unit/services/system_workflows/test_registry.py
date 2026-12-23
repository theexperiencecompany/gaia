"""What the engine reads for each built-in task: the briefs' declared behaviour, a user's for the rest."""

import pytest

from app.constants.briefing import (
    DAILY_BRIEFING_TASK_KEY,
    WEEKLY_DIGEST_TASK_KEY,
)
from app.services.system_workflows.behaviour import USER_WORKFLOW_BEHAVIOUR
from app.services.system_workflows.registry import (
    behaviour_of,
)

pytestmark = pytest.mark.unit

BRIEF_KEYS = (DAILY_BRIEFING_TASK_KEY, WEEKLY_DIGEST_TASK_KEY)


@pytest.mark.parametrize("key", [None, "calendar:meeting_prep", "unknown"])
def test_a_task_without_a_declaration_is_treated_as_the_users(key: str | None) -> None:
    assert behaviour_of(key) is USER_WORKFLOW_BEHAVIOUR


@pytest.mark.parametrize("key", BRIEF_KEYS)
def test_a_brief_is_unpausable_and_silent_on_failure(key: str) -> None:
    behaviour = behaviour_of(key)

    assert (behaviour.pausable, behaviour.notify_on_failure) == (False, False)
