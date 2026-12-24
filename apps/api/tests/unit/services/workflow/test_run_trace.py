"""Recording a workflow run's tool calls, and rendering the previous run.

The trace is what replaces the checkpoint threads a workflow run now drops: if
it loses the order, the arguments, or the subagent that actually made a call,
the next run is told nothing useful about the last one.
"""

from datetime import UTC, datetime
import json
from types import SimpleNamespace

import pytest

from app.models.workflow_execution_models import (
    RESULT_DIGEST_MAX_CHARS,
    RecordedCall,
    build_result_digest,
)
from app.services.workflow.run_trace import LAST_RUN_MAX_CALLS, render_last_run


@pytest.mark.unit
class TestResultDigest:
    """The digest is read back as data, so it must never stop mid-structure.

    Regression: the digest was a blind text[:400] slice. A list_todos
    result was cut mid-token, so parse_result could no longer read it, every
    $last_run.<TOOL>.<path> against it silently resolved to nothing, and a
    replay's narration described one truncated fragment as the whole run.
    """

    def _todos(self, count: int) -> str:
        return json.dumps(
            {
                "todos": [
                    {
                        "title": f"Sample todo {index}",
                        "description": None,
                        "labels": [],
                        "priority": "none",
                        "project_id": "6a8b603ca9491c1710262563",
                        "completed": False,
                        "subtasks": [],
                    }
                    for index in range(count)
                ]
            }
        )

    def test_an_oversized_envelope_sheds_the_nested_list_and_stays_parseable(self) -> None:
        """Seen live: a 5-email fetch was digested as a blind 4000-char slice instead of shedding the list under data, breaking $last_run and the empty-result check."""
        envelope = json.dumps(
            {
                "data": {
                    "fetched_count": 40,
                    "truncated": False,
                    "messages": [
                        {"id": f"m{index}", "subject": f"Subject {index}", "body": "x" * 300}
                        for index in range(40)
                    ],
                },
                "error": None,
                "successful": True,
            }
        )

        digest = build_result_digest(envelope)

        assert len(digest) <= RESULT_DIGEST_MAX_CHARS
        parsed = json.loads(digest)
        assert parsed["successful"] is True
        assert parsed["data"]["fetched_count"] == 40
        assert parsed["data"]["messages"], "dropping every element defeats the digest"
        first = parsed["data"]["messages"][0]
        assert set(first) == {"id", "subject", "body"}, "whole elements, never half of one"
        assert first["id"] == "m0"
        assert first["subject"] == "Subject 0"

    def test_the_bound_holds_when_the_bulk_is_not_in_a_list(self) -> None:
        """Regression: shedding only trimmed the largest list, so a big sibling field (html beside links) held the digest over bound and was refused after the tool ran."""
        raw = json.dumps({"success": True, "data": {"html": "<p>" * 2000, "links": [1, 2]}})

        digest = build_result_digest(raw)

        assert len(digest) <= RESULT_DIGEST_MAX_CHARS
        parsed = json.loads(digest)
        assert parsed["success"] is True
        assert parsed["data"]["links"] == [1, 2]
        assert RecordedCall(tool_name="fetch", result_digest=digest).result_digest == digest

    def test_an_oversized_object_with_no_list_stays_parseable(self) -> None:
        """A large object with nothing to shed was sliced mid-token, breaking every $last_run.<TOOL>.<path> lookup against it."""
        raw = json.dumps({"cursor": "tok_9", "page": {"text": "t" * 6000}})

        parsed = json.loads(build_result_digest(raw))

        assert parsed["cursor"] == "tok_9"
        assert parsed["page"]["text"].startswith("t")
        assert len(parsed["page"]["text"]) < 6000

    def test_strings_are_cut_before_whole_elements_are_shed(self) -> None:
        """Three overflowing messages must all survive with bodies cut, not shed down to the one message that fit untrimmed."""
        raw = json.dumps(
            {"messages": [{"id": f"m{index}", "body": "x" * 3000} for index in range(3)]}
        )

        parsed = json.loads(build_result_digest(raw))

        assert [message["id"] for message in parsed["messages"]] == ["m0", "m1", "m2"]
        assert all(len(message["body"]) < 3000 for message in parsed["messages"])

    def test_the_bound_holds_for_a_value_with_nothing_left_to_cut(self) -> None:
        raw = json.dumps({f"key_{index}": index for index in range(2000)})

        assert len(build_result_digest(raw)) <= RESULT_DIGEST_MAX_CHARS

    def test_elements_too_big_to_fit_are_trimmed_rather_than_all_dropped(self) -> None:
        """Seen live: nine oversized emails were digested as "messages": []; each element's id/subject must survive with only its body cut."""
        envelope = json.dumps(
            {
                "data": {
                    "fetched_count": 9,
                    "messages": [
                        {"id": f"m{index}", "subject": f"Subject {index}", "body": "x" * 6000}
                        for index in range(9)
                    ],
                },
                "successful": True,
            }
        )

        digest = build_result_digest(envelope)

        assert len(digest) <= RESULT_DIGEST_MAX_CHARS
        parsed = json.loads(digest)
        messages = parsed["data"]["messages"]
        assert len(messages) >= 3, "the record must keep items, not just the count"
        assert messages[0]["id"] == "m0"
        assert messages[0]["subject"] == "Subject 0"
        assert len(messages[0]["body"]) < 6000

    def test_an_oversized_json_result_stays_parseable(self) -> None:
        digest = build_result_digest(self._todos(200))

        assert len(digest) <= RESULT_DIGEST_MAX_CHARS
        parsed = json.loads(digest)  # the whole point: still JSON
        assert isinstance(parsed["todos"], list)
        assert parsed["todos"], "dropping every element defeats the digest"
        assert parsed["todos"][0]["title"] == "Sample todo 0"

    def test_whole_elements_are_dropped_never_half_of_one(self) -> None:
        parsed = json.loads(build_result_digest(self._todos(200)))

        for todo in parsed["todos"]:
            assert set(todo) == {
                "title",
                "description",
                "labels",
                "priority",
                "project_id",
                "completed",
                "subtasks",
            }

    def test_a_bare_oversized_list_stays_a_valid_list(self) -> None:
        raw = json.dumps([{"id": index, "pad": "p" * 80} for index in range(200)])

        parsed = json.loads(build_result_digest(raw))

        assert isinstance(parsed, list)
        assert parsed and parsed[0]["id"] == 0
        assert all(set(item) == {"id", "pad"} for item in parsed)

    def test_it_sheds_the_biggest_list_and_keeps_the_rest_of_the_payload(self) -> None:
        """A cursor sitting beside a huge list must survive the bounding."""
        raw = json.dumps(
            {
                "next_cursor": "abc123",
                "tags": ["a", "b"],
                "items": [{"id": index, "pad": "p" * 80} for index in range(200)],
            }
        )

        parsed = json.loads(build_result_digest(raw))

        assert parsed["next_cursor"] == "abc123", "the cursor is the whole point of $last_run"
        assert parsed["tags"] == ["a", "b"], "the small list must not be the one shed"
        assert len(parsed["items"]) < 200

    def test_an_oversized_payload_with_no_list_is_still_bounded(self) -> None:
        raw = json.dumps({"blob": "b" * (RESULT_DIGEST_MAX_CHARS * 2)})

        digest = build_result_digest(raw)

        assert len(digest) <= RESULT_DIGEST_MAX_CHARS

    def test_the_digest_spends_its_budget_on_content_not_whitespace(self) -> None:
        digest = build_result_digest(json.dumps({"items": [{"id": i} for i in range(400)]}))

        assert '", "' not in digest and '": ' not in digest, "must be compact JSON"

    def test_a_result_that_fits_is_kept_verbatim(self) -> None:
        assert build_result_digest('{"count": 3}') == '{"count": 3}'

    def test_a_non_json_result_is_bounded_as_text(self) -> None:
        digest = build_result_digest("x" * (RESULT_DIGEST_MAX_CHARS + 500))

        assert len(digest) == RESULT_DIGEST_MAX_CHARS

    def test_no_result_is_an_empty_digest(self) -> None:
        assert build_result_digest(None) == ""


@pytest.mark.unit
@pytest.mark.parametrize(
    ("calls", "left_out"),
    [(LAST_RUN_MAX_CALLS, None), (LAST_RUN_MAX_CALLS + 2, "... and 2 more calls")],
    ids=["all of them fit", "two too many"],
)
def test_the_next_run_reads_the_first_calls_of_the_last_and_how_many_it_does_not(
    calls: int, left_out: str | None
) -> None:
    trace = [RecordedCall(tool_name=f"CALL_{index}") for index in range(calls)]
    # Its playbook decision is no call the next run should copy, or count.
    trace.append(RecordedCall(tool_name="decline_playbook"))
    ran = datetime(2026, 11, 3, 9, 30, tzinfo=UTC)
    run = SimpleNamespace(
        completed_at=ran, started_at=ran, status="success", summary=None, trace=trace
    )

    lines = render_last_run(run).splitlines()

    assert [line for line in lines if line.startswith("CALL_")] == [
        f"CALL_{index}({{}})" for index in range(LAST_RUN_MAX_CALLS)
    ]
    assert [line for line in lines if "more calls" in line] == ([left_out] if left_out else [])
    assert not any("decline_playbook" in line for line in lines)
