"""What a run did, as the task's page lists it: the work, in words, without GAIA's own housekeeping."""

import pytest

from app.models.workflow_execution_models import RecordedCall
from app.services.tasks.run_steps import steps_of

NOTES = "/workspace/gaia-tasks/news-e76c3b34/canvas.md"

pytestmark = pytest.mark.unit


def _said(*calls: RecordedCall) -> list[str]:
    return [step.label for step in steps_of(calls)]


def _call(name: str, **fields: object) -> RecordedCall:
    return RecordedCall.model_validate({"tool_name": name, **fields})


def test_a_run_reads_as_what_it_did_and_never_as_what_a_tool_returned() -> None:
    raw = '{"web": [{"url": "https://x.test"}]}'

    [step] = steps_of([_call("web_search_tool", result_digest=raw)])

    assert step.model_dump() == {"app": None, "label": "Searching the web", "failed": False}


def test_gaia_finding_its_tools_and_keeping_its_notes_is_left_out() -> None:
    assert _said(
        _call("retrieve_tools"),
        _call("plan_steps"),
        _call("read", args={"path": NOTES}),
        _call("write", args={"path": NOTES}),
        _call("get_task"),
        _call("write_playbook"),
        _call("GMAIL_SEND_EMAIL", tool_category="gmail"),
        _call("finish_task"),
    ) == ["Sending the email"]


def test_a_step_in_an_app_names_the_app_and_not_again_in_its_words() -> None:
    [step] = steps_of([_call("SPOTIFY_ADD_TO_QUEUE", tool_category="spotify")])

    assert (step.app, step.label) == ("spotify", "Add To Queue")


def test_a_file_that_is_not_its_notes_is_work() -> None:
    assert _said(_call("write", args={"path": "/workspace/report.md"}), _call("read")) == [
        "Writing a file",
        "Reading a file",
    ]


def test_the_same_step_in_a_row_is_said_once_but_a_failed_one_stands_out() -> None:
    steps = steps_of(
        [
            _call("web_search_tool"),
            _call("web_search_tool"),
            _call("web_search_tool", failed=True),
            _call("fetch_webpages"),
            _call("web_search_tool"),
        ]
    )

    assert [(step.label, step.failed) for step in steps] == [
        ("Searching the web", False),
        ("Searching the web", True),
        ("Reading the page", False),
        ("Searching the web", False),
    ]
