"""The morning brief lists every open action task the desk opened, its own run's included."""

import pytest

from app.agents.prompts.inbox_desk_prompts import INBOX_DESK_RUN_GUIDANCE
from app.constants.tasks import TaskFlag
from app.services.briefing.work import _NEEDS_USER


@pytest.mark.regression
def test_the_desk_opens_an_action_task_the_brief_lists_as_needing_the_user() -> None:
    """Regression: a run opened Kotak and Cloudflare action items, then left them out as old news."""
    assert f'flags=["{TaskFlag.ACTION_NEEDED}"]' in INBOX_DESK_RUN_GUIDANCE
    assert TaskFlag.ACTION_NEEDED in _NEEDS_USER
