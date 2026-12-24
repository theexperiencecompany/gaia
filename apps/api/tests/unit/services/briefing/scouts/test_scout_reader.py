"""Reading a replayed result into signals by the learned paths, and refusing a moved shape."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import cast

import pytest
from tests.helpers import at, captured_wide_event

from app.constants.scouts import SCOUT_SIGNAL_CEILING
from app.models.scout_models import PeopleRole, SignalFields, SignalImportance, SignalSource
from app.services.briefing.scouts.reader import (
    answer_of,
    auto_source,
    figures_of,
    list_path,
    read_records,
    text_records,
)
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.workflow.playbook.evaluator import PlaceholderError

GITHUB = ScoutIntegration(integration_id="github", name="GitHub")
SOURCE = SignalSource(
    step_id="reviews",
    kind="pull request waiting on your review",
    items_path="items",
    fields=SignalFields(
        external_id="number",
        title="title",
        url="html_url",
        due_at="due",
        state="state",
        people="author",
        created_at="created",
        updated_at="updated",
    ),
)


def _pr(number: int, **extra: object) -> dict[str, object]:
    return {"number": number, "title": f"PR {number}", "html_url": f"https://gh/{number}", **extra}


class TestReadingItems:
    def test_each_item_becomes_a_signal_with_its_learned_fields(self) -> None:
        values = {"reviews": {"items": [_pr(7, state="open", author="ana", due="2026-10-30")]}}

        [signal] = read_records(GITHUB, [SOURCE], values)

        assert signal.model_dump(exclude={"due_at"}) == {
            "integration_id": "github",
            "app": "GitHub",
            "external_id": "7",
            "kind": "pull request waiting on your review",
            "title": "PR 7",
            "why": None,
            "importance": SignalImportance.NORMAL,
            "people": ["ana"],
            "people_role": None,
            "people_you": [],
            "url": "https://gh/7",
            "state": "open",
            "amount": None,
            "amount_unit": None,
            "figures": {},
            "due_label": None,
            "text": None,
            "author": None,
            "created_at": None,
            "updated_at": None,
            "thread": None,
            "question": None,
        }
        assert signal.due_at == datetime(2026, 10, 30, tzinfo=UTC)

    def test_the_user_is_told_apart_from_a_teammate_by_their_own_handle(self) -> None:
        """Aryan's brief said "Aryan is waiting on your review" about Aryan himself."""
        source = SOURCE.model_copy(
            update={"fields": SOURCE.fields.model_copy(update={"people": "assignees"})}
        )
        pr = _pr(7, state="open", author="ana", due="2026-10-30")
        pr["assignees"] = [
            {"name": "Aryan Randeriya", "login": "Aryan-Randeriya"},
            {"name": "Sam Lee", "login": "samlee"},
            "ARYAN@HEYGAIA.IO",
        ]
        mine = replace(GITHUB, handles=frozenset({"aryan-randeriya", "aryan@heygaia.io"}))

        [signal] = read_records(mine, [source], {"reviews": {"items": [pr]}})

        assert signal.people == ["Aryan Randeriya", "Sam Lee", "ARYAN@HEYGAIA.IO"]
        assert signal.people_you == ["Aryan Randeriya", "ARYAN@HEYGAIA.IO"]

    def test_a_teammate_named_after_the_users_handle_is_not_the_user(self) -> None:
        """A display name is free text anyone can set; only an account's own id field is the user."""
        source = SOURCE.model_copy(
            update={"fields": SOURCE.fields.model_copy(update={"people": "assignees"})}
        )
        pr = _pr(7, state="open")
        pr["assignees"] = [
            {"name": "aryan-randeriya", "login": "mallory"},
            {"display_name": "ARYAN@HEYGAIA.IO", "id": "u-9"},
        ]
        mine = replace(GITHUB, handles=frozenset({"aryan-randeriya", "aryan@heygaia.io"}))

        [signal] = read_records(mine, [source], {"reviews": {"items": [pr]}})

        assert signal.people_you == []

    def test_an_app_with_no_known_handle_marks_nobody_as_the_user(self) -> None:
        source = SOURCE.model_copy(
            update={"fields": SOURCE.fields.model_copy(update={"people": "assignees"})}
        )
        pr = _pr(7, state="open", author="ana", due="2026-10-30")
        pr["assignees"] = [{"name": "Aryan Randeriya", "login": "Aryan-Randeriya"}, 7]

        [signal] = read_records(GITHUB, [source], {"reviews": {"items": [pr]}})

        assert (signal.people, signal.people_you) == (["Aryan Randeriya"], [])

    def test_the_peoples_part_and_the_texts_author_are_read_as_the_scout_learned_them(
        self,
    ) -> None:
        """Audit: people carried no role, and a quote's author was whoever came first."""
        source = SOURCE.model_copy(
            update={
                "fields": SOURCE.fields.model_copy(
                    update={
                        "people": "reviewers",
                        "people_role": PeopleRole.REVIEWER,
                        "text": "last_comment.body",
                        "author": "last_comment.user",
                    }
                )
            }
        )
        item = _pr(
            7,
            reviewers=[{"login": "sam"}],
            last_comment={"body": "Can you rebase?", "user": {"login": "ana"}},
        )

        [signal] = read_records(GITHUB, [source], {"reviews": {"items": [item]}})

        assert (signal.people, signal.people_role, signal.text, signal.author) == (
            ["sam"],
            PeopleRole.REVIEWER,
            "Can you rebase?",
            "ana",
        )

    @pytest.mark.parametrize(("raw", "read"), [(1250, 1250.0), (99.5, 99.5), ("42.10", 42.1)])
    def test_an_items_figure_reads_as_a_number_in_its_sources_unit(
        self, raw: object, read: float
    ) -> None:
        source = SOURCE.model_copy(
            update={
                "fields": SOURCE.fields.model_copy(update={"amount": "total", "text": "body"}),
                "amount_unit": "USD",
            }
        )
        values = {"reviews": {"items": [_pr(1, total=raw, body="Can you look today?")]}}

        [signal] = read_records(GITHUB, [source], values)

        assert (signal.amount, signal.amount_unit, signal.text) == (
            read,
            "USD",
            "Can you look today?",
        )

    def test_a_dated_item_carries_what_its_sources_date_means(self) -> None:
        """Regression: a lead's next follow-up date read as when someone replied."""
        source = SOURCE.model_copy(update={"due_label": "next follow-up scheduled"})
        values = {"reviews": {"items": [_pr(1, due="2026-10-30"), _pr(2)]}}

        dated, undated = read_records(GITHUB, [source], values)

        assert (dated.due_label, undated.due_label) == ("next follow-up scheduled", None)

    def test_an_item_without_a_figure_carries_no_unit(self) -> None:
        source = SOURCE.model_copy(
            update={
                "fields": SOURCE.fields.model_copy(update={"amount": "total"}),
                "amount_unit": "USD",
            }
        )

        [signal] = read_records(GITHUB, [source], {"reviews": {"items": [_pr(1)]}})

        assert (signal.amount, signal.amount_unit) == (None, None)

    def test_an_empty_figure_and_empty_text_read_as_absent(self) -> None:
        source = SOURCE.model_copy(
            update={
                "fields": SOURCE.fields.model_copy(update={"amount": "total", "text": "body"}),
                "amount_unit": "USD",
            }
        )

        [signal] = read_records(
            GITHUB, [source], {"reviews": {"items": [_pr(1, total="", body="")]}}
        )

        assert (signal.amount, signal.amount_unit, signal.text) == (None, None, None)

    def test_the_items_own_creation_and_update_times_are_carried(self) -> None:
        dated = SOURCE.model_copy(
            update={
                "fields": SOURCE.fields.model_copy(
                    update={"created_at": "created_at", "updated_at": "updated_at"}
                )
            }
        )
        values = {
            "reviews": {
                "items": [
                    _pr(110, created_at="2025-06-18T09:00:00Z", updated_at="2025-06-19T10:30:00")
                ]
            }
        }

        [signal] = read_records(GITHUB, [dated], values)

        assert (signal.created_at, signal.updated_at) == (
            datetime(2025, 6, 18, 9, 0, tzinfo=UTC),
            datetime(2025, 6, 19, 10, 30, tzinfo=UTC),
        )

    def test_an_undated_source_carries_no_creation_time(self) -> None:
        [signal] = read_records(GITHUB, [SOURCE], {"reviews": {"items": [_pr(1)]}})

        assert (signal.created_at, signal.updated_at) == (None, None)

    def test_every_replayed_item_starts_normal_whatever_its_due_date(self) -> None:
        """Replay reset importance to due-date; the judge decides it now."""
        values = {"reviews": {"items": [_pr(1, due="2026-10-20"), _pr(2, due="2026-10-30")]}}

        signals = read_records(GITHUB, [SOURCE], values)

        assert [s.importance for s in signals] == [SignalImportance.NORMAL] * 2

    def test_a_flag_state_reads_as_its_field_and_value(self) -> None:
        """Todoist's checked: false was refused as "state is a bool" and the scout never froze."""
        source = SOURCE.model_copy(
            update={"fields": SOURCE.fields.model_copy(update={"state": "flags.checked"})}
        )
        values = {"reviews": {"items": [_pr(1, flags={"checked": False})]}}

        [signal] = read_records(GITHUB, [source], values)

        assert signal.state == "checked: false"

    def test_a_true_flag_reads_as_its_innermost_field_and_true(self) -> None:
        source = SOURCE.model_copy(
            update={"fields": SOURCE.fields.model_copy(update={"state": "a.flags.checked"})}
        )
        values = {"reviews": {"items": [_pr(1, a={"flags": {"checked": True}})]}}

        [signal] = read_records(GITHUB, [source], values)

        assert signal.state == "checked: true"

    def test_a_person_object_skips_an_empty_or_non_text_name_for_the_next_key(self) -> None:
        values = {
            "reviews": {
                "items": [
                    _pr(1, author={"name": "", "displayName": "Bo"}),
                    _pr(2, author={"name": 5, "displayName": "Cy"}),
                ]
            }
        }

        first, second = read_records(GITHUB, [SOURCE], values)

        assert (first.people, second.people) == (["Bo"], ["Cy"])

    def test_people_given_as_person_objects_read_as_their_names(self) -> None:
        """Google Docs owners [{displayName}] were refused as "people is a list"."""
        values = {
            "reviews": {
                "items": [
                    _pr(1, author=[{"displayName": "Sankalp"}, {"login": "ana", "id": 4}]),
                    _pr(2, author={"name": "Bo", "displayName": "Bo D."}),
                ]
            }
        }

        first, second = read_records(GITHUB, [SOURCE], values)

        assert (first.people, second.people) == (["Sankalp", "ana"], ["Bo"])

    def test_optional_fields_left_empty_read_as_absent(self) -> None:
        values = {"reviews": {"items": [_pr(7, due="", author=["ana", "bo"])]}}

        [signal] = read_records(GITHUB, [SOURCE], values)

        assert (signal.due_at, signal.people, signal.state) == (None, ["ana", "bo"], None)

    def test_an_item_in_an_archived_repository_is_left_out(self) -> None:
        """The founder's brief listed unstarted issues from a repo archived as an old snapshot."""
        values = {
            "reviews": {
                "items": [
                    _pr(110, repository={"full_name": "acme/backend", "archived": True}),
                    _pr(111, archived=True),
                    _pr(7, repository={"full_name": "acme/www", "archived": False}),
                ]
            }
        }

        assert [s.external_id for s in read_records(GITHUB, [SOURCE], values)] == ["7"]

    def test_a_result_of_only_archived_items_is_a_quiet_day(self) -> None:
        values = {"reviews": {"items": [_pr(110, repository={"archived": True})]}}

        assert read_records(GITHUB, [SOURCE], values) == []

    def test_an_empty_list_is_a_quiet_day(self) -> None:
        assert read_records(GITHUB, [SOURCE], {"reviews": {"items": []}}) == []

    def test_a_runaway_list_stops_at_the_safety_ceiling(self) -> None:
        values = {"reviews": {"items": [_pr(n) for n in range(SCOUT_SIGNAL_CEILING + 5)]}}

        assert len(read_records(GITHUB, [SOURCE], values)) == SCOUT_SIGNAL_CEILING


class TestOneMalformedItem:
    async def test_an_item_missing_its_required_fields_is_skipped_and_logged(self) -> None:
        """One untitled task raised, the replay relearned, and the relearn failed on it too."""
        values = {"reviews": {"items": [_pr(1), _pr(2, title=""), {"title": "no id"}, _pr(3)]}}

        async with captured_wide_event() as event:
            signals = read_records(GITHUB, [SOURCE], values)

        assert [s.external_id for s in signals] == ["1", "3"]
        assert event["warnings"] == [
            {
                "msg": "briefing.scout_items_unread",
                "integration_id": "github",
                "step_id": "reviews",
                "items": 4,
                "skipped": 2,
                "skip_reason": "title is a str, not the value the scout learned",
                "unread_fields": [],
            }
        ]

    @pytest.mark.parametrize(
        ("extra", "field", "empty"),
        [
            ({"author": {"id": 4}}, "people", []),
            ({"author": [{"id": 4}, "ana", ""]}, "people", ["ana"]),
            ({"due": "next week-ish"}, "due_at", None),
            ({"created": "a while back"}, "created_at", None),
            ({"updated": "lately"}, "updated_at", None),
            ({"html_url": {"href": "x"}}, "url", None),
            ({"html_url": "https://api.github.com/repos/o/r/pulls/1813"}, "url", None),
            ({"state": ["open"]}, "state", None),
        ],
        ids=[
            "person with no name",
            "people not all names",
            "due not a date",
            "created not a date",
            "updated not a date",
            "url not text",
            "url an API endpoint, not a page (GitHub notifications, 2026-11-22)",
            "state not text",
        ],
    )
    async def test_an_optional_field_that_cannot_be_read_is_left_empty(
        self, extra: dict[str, object], field: str, empty: object
    ) -> None:
        values = {"reviews": {"items": [_pr(1, **extra)]}}

        async with captured_wide_event() as event:
            [signal] = read_records(GITHUB, [SOURCE], values)

        assert (signal.external_id, signal.title, getattr(signal, field)) == ("1", "PR 1", empty)
        [warning] = event["warnings"]
        assert (warning["skipped"], warning["unread_fields"]) == (0, [field])

    @pytest.mark.parametrize(
        ("extra", "field"),
        [
            ({"total": True}, "amount"),
            ({"total": "a lot"}, "amount"),
            ({"total": {"value": 3}}, "amount"),
            ({"body": {"x": 1}}, "text"),
        ],
        ids=["figure a flag", "figure not numeric", "figure an object", "text not text"],
    )
    async def test_a_figure_or_text_that_cannot_be_read_is_left_empty(
        self, extra: dict[str, object], field: str
    ) -> None:
        source = SOURCE.model_copy(
            update={
                "fields": SOURCE.fields.model_copy(update={"amount": "total", "text": "body"}),
                "amount_unit": "USD",
            }
        )

        async with captured_wide_event() as event:
            [signal] = read_records(GITHUB, [source], {"reviews": {"items": [_pr(1, **extra)]}})

        assert (signal.external_id, getattr(signal, field), signal.amount_unit) == ("1", None, None)
        [warning] = event["warnings"]
        assert (warning["skipped"], warning["unread_fields"]) == (0, [field])

    async def test_a_cleanly_read_result_logs_nothing(self) -> None:
        async with captured_wide_event() as event:
            read_records(GITHUB, [SOURCE], {"reviews": {"items": [_pr(1, author="ana")]}})

        assert "warnings" not in event


class TestAMovedShape:
    @pytest.mark.parametrize(
        ("values", "message"),
        [
            (
                {"reviews": {"results": []}},
                "$steps.reviews.items is not in step 'reviews''s result",
            ),
            (
                {"reviews": {"items": {"number": 1}}},
                "reviews's items is a dict, not the value the scout learned",
            ),
            (
                {"reviews": {"items": [{"title": "no id"}, {"title": "nor here"}]}},
                "$steps.reviews is not in the current for_each element",
            ),
            (
                {"reviews": {"items": [{"number": 1}]}},
                "$steps.reviews is not in the current for_each element",
            ),
            (
                {"reviews": {"items": [{**_pr(1), "number": True}]}},
                "external_id is a bool, not the value the scout learned",
            ),
            (
                {"reviews": {"items": [_pr(1, title={"text": "x"})]}},
                "title is a dict, not the value the scout learned",
            ),
            (
                {"reviews": {"items": ["PR 1", 2]}},
                "$steps.reviews is not in the current for_each element",
            ),
        ],
        ids=[
            "no list",
            "not a list",
            "no item has an id",
            "no title",
            "id not text",
            "title not text",
            "items not objects",
        ],
    )
    def test_a_result_where_no_item_reads_raises(
        self, values: dict[str, object], message: str
    ) -> None:
        with pytest.raises(PlaceholderError) as raised:
            read_records(GITHUB, [SOURCE], values)

        assert raised.value.message == message

    def test_a_moved_shape_says_why_and_how_to_recover(self) -> None:
        with pytest.raises(PlaceholderError) as raised:
            read_records(GITHUB, [SOURCE], {"reviews": {"items": "x"}})

        assert (raised.value.why, raised.value.fix) == (
            "the app's result no longer has the shape the scout froze",
            "relearn the scout against the app's current results",
        )


def test_an_item_carries_the_thread_its_learned_path_names() -> None:
    source = SOURCE.model_copy(
        update={"fields": SOURCE.fields.model_copy(update={"thread": "repo.id"})}
    )
    values = {"reviews": {"items": [_pr(7, repo={"id": 4410})]}}

    [signal] = read_records(GITHUB, [source], values)

    assert signal.thread == "4410"


class TestMappingAnAnswerByItsKeys:
    def test_the_longest_list_of_objects_is_read_by_the_keys_its_first_item_holds(self) -> None:
        """Composio wraps a list in data; a short side list must not win over the items."""
        answer = {
            "data": {
                "labels": [{"id": "l1", "name": "bug"}],
                "issues": [
                    {
                        "id": "ENG-1",
                        "title": "Fix login",
                        "url": "https://linear.app/eng/1",
                        "state": "open",
                        "created_at": "2026-12-12T10:00:00Z",
                        "updatedAt": "2026-12-13T10:00:00Z",
                    },
                    {"id": "ENG-2", "title": "Ship brief"},
                ],
                "count": 2,
            },
            "successful": True,
        }

        assert auto_source(answer, "baseline", "issues") == SignalSource(
            step_id="baseline",
            kind="issues",
            items_path="data.issues",
            fields=SignalFields(
                external_id="id",
                title="title",
                url="url",
                state="state",
                created_at="created_at",
                updated_at="updatedAt",
            ),
        )

    def test_a_title_that_is_no_plain_text_is_passed_over_for_the_next_key(self) -> None:
        """Notion's title is a rich-text list; its name-like key is read instead."""
        answer = [{"id": "p1", "title": [{"plain_text": "Roadmap"}], "name": "Roadmap"}]

        source = auto_source(answer, "baseline", "pages")

        assert source is not None
        assert (source.items_path, source.fields.title) == ("", "name")

    def test_a_key_with_a_dot_is_never_a_path_and_does_not_stop_the_search(self) -> None:
        """A dotted key would read as a nested path; the lists after it are still looked at."""
        answer = {
            "v1.items": [{"id": "1", "title": "a"}, {"id": "2", "title": "b"}],
            "items": [{"id": "3", "title": "c"}],
        }

        source = auto_source(answer, "baseline", "items")

        assert source is not None and source.items_path == "items"

    def test_a_shorter_list_of_readable_items_beats_a_longer_one_of_none(self) -> None:
        """Review: two metadata rows outranked the one notification and the app read as empty."""
        answer = {
            "metadata": [{"value": 1}, {"value": 2}],
            "notifications": [{"id": "n1", "title": "urgent"}],
        }

        source = auto_source(answer, "baseline", "notifications")

        assert source is not None and source.items_path == "notifications"

    def test_lists_are_ranked_by_the_items_that_read_not_by_their_rows(self) -> None:
        """Review: a list with one readable row and two bare ones outranked two readable issues."""
        answer = {
            "metadata": [{"id": "m1", "title": "meta"}, {"value": 1}, {"value": 2}],
            "issues": [{"id": "i1", "title": "one"}, {"id": "i2", "title": "two"}],
        }

        source = auto_source(answer, "baseline", "issues")

        assert source is not None and source.items_path == "issues"

    def test_an_item_with_an_id_but_no_title_is_not_counted_as_readable(self) -> None:
        answer = {
            "people": [{"id": "1", "title": "a"}, {"id": "2"}, {"id": "3"}],
            "issues": [{"id": "i1", "title": "one"}, {"id": "i2", "title": "two"}],
        }

        source = auto_source(answer, "baseline", "issues")

        assert source is not None and source.items_path == "issues"

    def test_a_list_under_an_empty_key_is_never_chosen(self) -> None:
        """Review: an empty key gave the path "" and the extractor read the whole answer instead."""
        answer = {"": [{"id": "x", "title": "meta"}], "items": [{"id": "i", "title": "task"}]}

        source = auto_source(answer, "baseline", "items")

        assert source is not None and source.items_path == "items"

    @pytest.mark.parametrize(
        "items",
        [[{}, {"id": "i1", "title": "one"}], [{"id": "i1", "title": "one"}, {}]],
        ids=["blank-first", "blank-last"],
    )
    def test_a_blank_row_never_hides_the_readable_ones_beside_it(
        self, items: list[dict[str, str]]
    ) -> None:
        """Review: a blank first row rejected the whole list and the app read as empty."""
        source = auto_source({"items": items}, "baseline", "items")

        assert source is not None
        assert (source.items_path, source.fields.external_id, source.fields.title) == (
            "items",
            "id",
            "title",
        )

    def test_of_two_lists_as_long_the_first_is_read(self) -> None:
        answer = {"open": [{"id": "1", "title": "a"}], "closed": [{"id": "2", "title": "b"}]}

        source = auto_source(answer, "baseline", "items")

        assert source is not None and source.items_path == "open"
        flipped = {"closed": answer["closed"], "open": answer["open"]}
        first = auto_source(flipped, "baseline", "items")
        assert first is not None and first.items_path == "closed"

    def test_an_empty_id_is_passed_over_for_the_next_id_key(self) -> None:
        source = auto_source([{"id": "", "key": "K-1", "title": "a"}], "baseline", "items")

        assert source is not None and source.fields.external_id == "key"

    @pytest.mark.parametrize(
        "answer",
        [
            "plain text",
            [{"title": "no id"}],
            [{"id": "1"}],
            [],
        ],
        ids=["text", "no-id", "no-title", "empty"],
    )
    def test_an_answer_with_no_item_to_read_reads_as_nothing(self, answer: object) -> None:
        assert auto_source(answer, "baseline", "items") is None


class TestReadingText:
    def test_a_block_of_key_value_lines_is_one_record(self) -> None:
        text = "ID: em_1\nSubject: Bounced invoice\nDue date: 2026-12-20\n\nID: em_2\nSubject: Hi"

        assert text_records(text) == [
            {"id": "em_1", "subject": "Bounced invoice", "due_date": "2026-12-20"},
            {"id": "em_2", "subject": "Hi"},
        ]

    def test_a_line_of_pipe_pairs_is_one_record_each(self) -> None:
        text = (
            "ID: 1 | Title: Deploy failed | Status: error\nID: 2 | Title: Deploy ok | Status: ready"
        )

        assert text_records(text) == [
            {"id": "1", "title": "Deploy failed", "status": "error"},
            {"id": "2", "title": "Deploy ok", "status": "ready"},
        ]

    def test_a_line_of_two_pairs_ends_the_block_above_it_and_starts_a_new_one(self) -> None:
        text = "ID: a\nSubject: x\nID: 1 | Title: y\nNote: z"

        assert text_records(text) == [
            {"id": "a", "subject": "x"},
            {"id": "1", "title": "y"},
            {"note": "z"},
        ]

    def test_a_bullet_holding_one_pair_is_titled_by_its_whole_text(self) -> None:
        assert text_records("- Note: call Rick") == [{"title": "Note: call Rick"}]

    def test_a_bullet_is_a_record_titled_by_its_text(self) -> None:
        assert text_records("Open items:\n- Sign the agreement\n* Review the delivery") == [
            {"title": "Sign the agreement"},
            {"title": "Review the delivery"},
        ]

    def test_records_with_no_id_take_their_title_as_id(self) -> None:
        assert answer_of("- Sign the agreement\n- Review it") == [
            {"title": "Sign the agreement", "id": "Sign the agreement"},
            {"title": "Review it", "id": "Review it"},
        ]

    @pytest.mark.parametrize(
        "text",
        ["MCP tool error: upstream timed out", "Nothing to show today.", ""],
        ids=["error", "sentence", "empty"],
    )
    def test_text_with_no_titled_record_stays_text(self, text: str) -> None:
        """An MCP tool's failure reaches a replay as text; it must never read as an empty app."""
        assert answer_of(text) == text

    def test_a_json_document_followed_by_a_note_is_read_as_the_document(self) -> None:
        """Manicule's structured content reaches GAIA as JSON with notes after the separator."""
        answer = '{"items": [{"id": "d1", "title": "Review delivery"}]}\n\nInput adjusted: orgId'

        assert answer_of(answer) == {"items": [{"id": "d1", "title": "Review delivery"}]}

    def test_records_read_from_text_carry_their_mapped_fields(self) -> None:
        text = "ID: em_1\nSubject: Bounced invoice\nStatus: bounced"
        source = auto_source(answer_of(text), "inbox", "received emails")
        assert source is not None

        [signal] = read_records(GITHUB, [source], {"inbox": text})

        assert (signal.external_id, signal.title, signal.state) == (
            "em_1",
            "Bounced invoice",
            "bounced",
        )


class TestFigures:
    @pytest.mark.parametrize(
        ("value", "figures"),
        [
            (12, {"used": 12.0}),
            ("12.5", {"used": 12.5}),
            ("12 / 50", {"used": 12.0, "used_percent": 24.0}),
            ("1 / 3", {"used": 1.0, "used_percent": 33.3}),
            ("34%", {"used_percent": 34.0}),
            ("12 / 0", {"used": 12.0}),
            ("twelve", {}),
            (True, {}),
            (None, {}),
            (float("nan"), {}),
            (float("-inf"), {}),
            ("9" * 400, {}),
        ],
    )
    def test_a_value_reads_as_its_figures(self, value: object, figures: dict[str, float]) -> None:
        assert figures_of("used", value) == figures

    def test_an_answer_of_only_figures_is_one_account_record_named_by_its_step(self) -> None:
        """Firecrawl's credit usage holds no list: its figures are the account's own."""
        answer = {"data": {"remaining_credits": 480, "plan_credits": "500"}, "successful": True}
        source = auto_source(answer, "credits", "credit usage")
        assert source is not None and source.account

        [signal] = read_records(GITHUB, [source], {"credits": answer})

        assert (signal.external_id, signal.title, signal.figures) == (
            "credits",
            "credit usage",
            {"data.remaining_credits": 480.0, "data.plan_credits": 500.0},
        )

    def test_an_items_labelled_figures_are_read_by_their_paths(self) -> None:
        source = SOURCE.model_copy(
            update={"fields": SOURCE.fields.model_copy(update={"figures": {"errors": "stats.err"}})}
        )
        values = {"reviews": {"items": [_pr(7, stats={"err": "3 / 12"})]}}

        [signal] = read_records(GITHUB, [source], values)

        assert signal.figures == {"errors": 3.0, "errors_percent": 25.0}

    def test_an_answer_with_neither_items_nor_figures_maps_to_nothing(self) -> None:
        assert auto_source({"ok": "yes", "count": None}, "s", "k") is None

    def test_due_dates_and_people_are_mapped_by_their_keys(self) -> None:
        answer = [{"id": "T-1", "name": "Pay invoice", "dueDate": "2026-12-20", "assignee": "ana"}]

        source = auto_source(answer, "tasks", "tasks")

        assert source is not None
        assert (source.fields.due_at, source.fields.people) == ("dueDate", "assignee")


def test_a_task_titled_by_its_content_is_read() -> None:
    """Dec 19 live learn: Todoist's tasks hold their words in content, so none read."""
    answer = {"data": {"items": [{"id": "t1", "content": "Submit the YC application"}]}}

    source = auto_source(answer, "tasks", "tasks")

    assert source is not None and source.fields.title == "content"


class TestReadingProse:
    """Dec 19 live learn: Granola and Adspo answer in prose, so neither read anything."""

    def test_each_heading_is_one_record_with_its_section_as_text(self) -> None:
        text = (
            "## Weekly sync with Rick\nAction: send the deck\nby Friday.\n\n"
            "## Pricing call\nRick asked for annual billing."
        )

        assert answer_of(text) == [
            {
                "title": "Weekly sync with Rick",
                "text": "Action: send the deck by Friday.",
                "id": "Weekly sync with Rick",
            },
            {
                "title": "Pricing call",
                "text": "Rick asked for annual billing.",
                "id": "Pricing call",
            },
        ]

    def test_paragraphs_are_one_record_each_titled_by_their_first_line(self) -> None:
        text = "Nike ran 4 new ads.\nTwo are video.\n\nAllbirds paused its campaign."

        records = answer_of(text)

        assert isinstance(records, list)
        assert [(at(r, "title"), at(r, "text")) for r in records] == [
            ("Nike ran 4 new ads.", "Nike ran 4 new ads. Two are video."),
            ("Allbirds paused its campaign.", "Allbirds paused its campaign."),
        ]

    def test_one_paragraph_is_no_list_of_things_and_stays_text(self) -> None:
        assert answer_of("No meetings found for this range.") == "No meetings found for this range."


def test_markup_units_are_one_record_each_by_their_attributes() -> None:
    """Dec 19 live learn: Granola wraps each meeting in a tag; its wrapper and pagination read as records."""
    text = (
        '<pagination has_more="false"></pagination>'
        '<meetings_data user="me">'
        '<meeting id="m1" title="Weekly sync"><notes>Send the deck</notes></meeting>'
        '<meeting id="m2" title="Pricing call">Annual billing</meeting>'
        "</meetings_data>"
    )

    assert answer_of(text) == [
        {"id": "m1", "title": "Weekly sync", "text": "Send the deck"},
        {"id": "m2", "title": "Pricing call", "text": "Annual billing"},
    ]


def test_a_lone_wrapper_holding_a_message_is_no_record() -> None:
    """Dec 19 live learn: Granola said "no accessible meetings" inside its wrapper; it read as a meeting."""
    text = (
        '<meetings_data user="me">This account has no accessible meetings in the searched scope.'
        "</meetings_data>"
    )

    assert answer_of(text) == text


def test_a_unit_spanning_lines_is_one_record() -> None:
    text = '<meeting title="Weekly sync">Send\nthe deck</meeting><meeting title="Pricing">Annual</meeting>'

    assert answer_of(text) == [
        {"title": "Weekly sync", "text": "Send the deck", "id": "Weekly sync"},
        {"title": "Pricing", "text": "Annual", "id": "Pricing"},
    ]


def test_one_unit_named_apart_from_its_text_is_a_record() -> None:
    """One meeting this week is still a meeting: its title is its own, not its words."""
    assert answer_of('<meeting title="Weekly sync">Send the deck</meeting>') == [
        {"title": "Weekly sync", "text": "Send the deck", "id": "Weekly sync"}
    ]


def test_units_named_only_by_their_text_are_titled_by_it() -> None:
    assert answer_of("<brand>Nike</brand><brand>Allbirds</brand>") == [
        {"text": "Nike", "title": "Nike", "id": "Nike"},
        {"text": "Allbirds", "title": "Allbirds", "id": "Allbirds"},
    ]


def test_a_unit_with_a_name_keeps_its_text_out_of_the_title() -> None:
    records = answer_of('<brand name="Nike">4 new ads</brand><brand name="Allbirds">paused</brand>')

    assert isinstance(records, list)
    assert records[0] == {"name": "Nike", "text": "4 new ads", "id": "Nike"}


def test_of_two_repeated_units_the_one_that_repeats_most_is_read() -> None:
    text = (
        '<meeting title="A">a</meeting><meeting title="B">b</meeting><meeting title="C">c</meeting>'
        '<brand name="X">x</brand><brand name="Y">y</brand>'
    )

    records = answer_of(text)

    assert isinstance(records, list) and [
        r.get("title") for r in cast("list[dict[str, object]]", records)
    ] == [
        "A",
        "B",
        "C",
    ]


def test_an_account_answer_and_a_list_are_both_read() -> None:
    usage = {"remaining_credits": 480}
    tasks = [{"id": "t1", "title": "Pay rent"}]
    sources = [auto_source(usage, "credits", "credits"), auto_source(tasks, "tasks", "tasks")]

    signals = read_records(
        GITHUB, [s for s in sources if s is not None], {"credits": usage, "tasks": tasks}
    )

    assert [s.external_id for s in signals] == ["credits", "t1"]


def test_an_answers_own_figures_skip_unlabelled_and_dotted_keys_and_read_nested_ones() -> None:
    answer = {"": 3, "a.b": 5, "used": 2, "plan": {"limit": 10}}

    source = auto_source(answer, "usage", "usage")

    assert source is not None
    assert source.fields.figures == {"used": "used", "plan.limit": "plan.limit"}


@pytest.mark.parametrize("empty", [[], ""], ids=["list", "text"])
def test_an_empty_person_field_is_passed_over_for_the_next(empty: object) -> None:
    answer = [{"id": "T-1", "title": "Pay invoice", "assignees": empty, "assignee": "ana"}]

    source = auto_source(answer, "tasks", "tasks")

    assert source is not None and source.fields.people == "assignee"


class TestListPath:
    def test_the_longest_list_of_objects_holding_the_fields_is_found_by_its_path(self) -> None:
        answer = {
            "meta": [{"id": 1}],
            "issues": [{"id": 1, "title": "a"}, {"id": 2, "title": "b"}],
        }

        assert list_path(answer, frozenset({"id", "title"})) == (2, "issues")

    def test_a_list_nested_in_a_lists_first_element_is_found_with_its_index_path(self) -> None:
        answer = {"organizations": [{"name": "Acme", "servers": [{"id": "s1"}, {"id": "s2"}]}]}

        assert list_path(answer, frozenset({"id"})) == (2, "organizations.0.servers")

    def test_a_top_level_list_holding_a_list_is_reached_through_index_zero(self) -> None:
        assert list_path([{"servers": [{"id": "s1"}, {"id": "s2"}]}], frozenset({"id"})) == (
            2,
            "0.servers",
        )

    def test_of_two_lists_as_long_the_first_found_wins(self) -> None:
        answer = {"a": [{"id": 1}], "b": [{"id": 2}]}

        assert list_path(answer, frozenset({"id"})) == (1, "a")

    def test_a_list_missing_a_field_is_passed_over_and_no_list_is_none(self) -> None:
        assert list_path({"rows": [{"id": 1}]}, frozenset({"title"})) is None
        assert list_path({"count": 3}) is None
        assert list_path([]) is None

    def test_a_key_with_a_dot_is_never_a_path_step(self) -> None:
        assert list_path({"a.b": [{"id": 1}]}) is None
