"""What the page is answered when a task cannot take what was asked of it."""

import pytest

from app.constants.error_codes import TASK_RULE_BROKEN
from app.services.tasks.errors import changed_in_gmail, rule_broken

pytestmark = pytest.mark.unit


def test_a_broken_rule_is_the_askers_to_mend_and_says_which() -> None:
    refused = rule_broken("A reminder needs a time")

    assert (refused.status_code, refused.code, refused.message) == (
        422,
        TASK_RULE_BROKEN,
        "A reminder needs a time",
    )


def test_a_mail_changed_in_gmail_sends_the_user_there() -> None:
    refused = changed_in_gmail()

    assert (refused.status_code, refused.code, refused.message) == (
        409,
        TASK_RULE_BROKEN,
        "This mail was changed or sent in Gmail. Open it there.",
    )
