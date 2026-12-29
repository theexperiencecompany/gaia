"""query_json: the in-process structured JSON/JSONL query engine + tool.

Pure engine tests (filter/project/sort/count/dedupe/group + record parsing) plus
the tool end-to-end with the JuiceFS boundary mocked. It is safe by construction
(no subprocess, no eval, no file access beyond the one workspace file), so these
tests focus on correctness of the six operations.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.coding import query_json_tool
from app.agents.tools.coding.query_json_tool import (
    JSONRecord,
    _apply_query,
    _Condition,
    _load_records,
    _match_condition,
    _Query,
    query_json,
)
from app.constants.offload import MAX_FILTER_OUTPUT_CHARS

CONFIG: RunnableConfig = {"configurable": {"user_id": "u1", "conversation_id": "c1"}}

RECORDS: list[JSONRecord] = [
    {
        "from": "github",
        "subject": "PR merged",
        "isRead": False,
        "threadId": "t1",
        "time": "2026-06-03",
        "labels": ["INBOX", "UNREAD"],
    },
    {
        "from": "bob@co.com",
        "subject": "lunch?",
        "isRead": True,
        "threadId": "t2",
        "time": "2026-06-01",
        "labels": ["INBOX"],
    },
    {
        "from": "github",
        "subject": "issue opened",
        "isRead": True,
        "threadId": "t1",
        "time": "2026-06-02",
        "labels": ["INBOX"],
    },
]


def _letter_records(letters: str) -> list[JSONRecord]:
    return [{"letter": letter} for letter in letters]


def _jsonl(tmp_path: Path, records=RECORDS) -> Path:
    f = tmp_path / "inbox.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return f


def _mock_resolve(path: Path):
    return patch.object(query_json_tool, "resolve_user_file", AsyncMock(return_value=path))


# --- _match_condition -------------------------------------------------------- #


@pytest.mark.parametrize(
    "cond,expected",
    [
        (_Condition(field="from", op="contains", value="GIT"), True),  # case-insensitive
        (_Condition(field="from", op="contains", value="nope"), False),
        (_Condition(field="from", op="equals", value="github"), True),
        (_Condition(field="from", op="not_equals", value="github"), False),
        (_Condition(field="isRead", op="is_false"), True),
        (_Condition(field="isRead", op="is_true"), False),
        (_Condition(field="subject", op="exists"), True),
        (_Condition(field="missing", op="exists"), False),
        (_Condition(field="labels", op="in", value="UNREAD"), True),
        (_Condition(field="labels", op="in", value="SPAM"), False),
        (_Condition(field="time", op="gt", value="2026-06-01"), True),
        (_Condition(field="time", op="lt", value="2026-06-01"), False),
    ],
)
def test_match_condition(cond: _Condition, expected: bool) -> None:
    assert _match_condition(RECORDS[0], cond) is expected


@pytest.mark.parametrize(
    "op,actual,value,expected",
    [
        ("gt", 5, 3, True),
        ("gt", 3, 5, False),
        ("gt", 3, 3, False),
        ("lt", 3, 5, True),
        ("lt", 5, 3, False),
        ("lt", 3, 3, False),
        ("gt", "b", "a", True),
        ("gt", "a", "a", False),
        ("lt", "a", "b", True),
        ("lt", "a", "a", False),
    ],
)
def test_ordering_ops_are_strict_for_numbers_and_strings(
    op: str, actual: int | str, value: int | str, expected: bool
) -> None:
    cond = _Condition(field="n", op=op, value=value)
    assert _match_condition({"n": actual}, cond) is expected


def test_match_condition_type_mismatch_is_false_not_error() -> None:
    # gt across incompatible types must not raise.
    assert _match_condition({"n": "abc"}, _Condition(field="n", op="gt", value=5)) is False


# --- _apply_query ------------------------------------------------------------ #


def test_filter_and_project() -> None:
    out = _apply_query(
        RECORDS,
        _Query(
            where=[_Condition(field="from", op="contains", value="github")],
            match="all",
            fields=["subject"],
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert out == [{"subject": "PR merged"}, {"subject": "issue opened"}]


def test_match_any_is_or() -> None:
    out = _apply_query(
        RECORDS,
        _Query(
            where=[
                _Condition(field="from", op="equals", value="github"),
                _Condition(field="subject", op="contains", value="lunch"),
            ],
            match="any",
            fields=["threadId"],
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert len(out) == 3  # 2 github + 1 lunch


def test_count_only() -> None:
    out = _apply_query(
        RECORDS,
        _Query(
            where=[_Condition(field="isRead", op="is_true")],
            match="all",
            fields=None,
            sort_by=None,
            order="desc",
            limit=50,
            count_only=True,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert out == {"count": 2}


def test_sort_and_limit() -> None:
    out = _apply_query(
        RECORDS,
        _Query(
            where=[],
            match="all",
            fields=["time"],
            sort_by="time",
            order="desc",
            limit=1,
            count_only=False,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert out == [{"time": "2026-06-03"}]


def test_unique_by() -> None:
    out = _apply_query(
        RECORDS,
        _Query(
            where=[],
            match="all",
            fields=["threadId"],
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by="threadId",
            group_count_by=None,
        ),
    )
    assert isinstance(out, list)
    assert [r["threadId"] for r in out] == ["t1", "t2"]  # t1 deduped


def test_group_count_by_orders_groups_by_count_not_by_value() -> None:
    out = _apply_query(
        _letter_records("azamaam"),
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by="letter",
        ),
    )
    assert out == [
        {"value": "a", "count": 4},
        {"value": "m", "count": 2},
        {"value": "z", "count": 1},
    ]


def test_group_count_by() -> None:
    out = _apply_query(
        RECORDS,
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by="from",
        ),
    )
    assert out == [{"value": "github", "count": 2}, {"value": "bob@co.com", "count": 1}]


def test_sort_with_missing_field_does_not_crash() -> None:
    recs: list[JSONRecord] = [{"a": 1}, {"b": 2}]  # second lacks the sort key
    out = _apply_query(
        recs,
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by="a",
            order="asc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert len(out) == 2  # None-sorted last, no TypeError


# --- _load_records ----------------------------------------------------------- #


def test_load_jsonl(tmp_path: Path) -> None:
    records, dropped, truncated = _load_records(_jsonl(tmp_path))
    assert len(records) == 3 and dropped == 0 and truncated is False


def test_load_json_array(tmp_path: Path) -> None:
    f = tmp_path / "arr.json"
    f.write_text(json.dumps(RECORDS))
    records, dropped, _ = _load_records(f)
    assert len(records) == 3 and dropped == 0


def test_load_skips_malformed_lines(tmp_path: Path) -> None:
    f = tmp_path / "mixed.jsonl"
    f.write_text('{"a":1}\nnot json\n{"b":2}\n42\n')
    records, dropped, _ = _load_records(f)
    assert records == [{"a": 1}, {"b": 2}]
    assert dropped == 2  # "not json" + bare 42


# --- large-file defenses ----------------------------------------------------- #


def test_load_bounded_read_caps_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The whole file must NOT be read into memory — only the byte cap.
    monkeypatch.setattr(query_json_tool, "MAX_QUERY_INPUT_BYTES", 30)
    f = _jsonl(tmp_path, [{"n": i} for i in range(100)])
    records, _, truncated = _load_records(f)
    assert truncated is True
    assert 0 < len(records) < 100  # only the bounded prefix was parsed


def test_a_truncated_input_says_the_results_may_be_incomplete() -> None:
    """Without this note the model has no reason to doubt a confidently wrong partial answer."""
    assert query_json_tool._format_result([{"n": 1}], dropped=0, truncated=True).endswith(
        "\n\n[input truncated (file too large): results may be incomplete]"
    )


def test_load_caps_jsonl_record_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(query_json_tool, "MAX_QUERY_RECORDS", 5)
    records, _, truncated = _load_records(_jsonl(tmp_path, [{"n": i} for i in range(50)]))
    assert len(records) == 5 and truncated is True


def test_load_caps_array_record_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(query_json_tool, "MAX_QUERY_RECORDS", 5)
    f = tmp_path / "arr.json"
    f.write_text(json.dumps([{"n": i} for i in range(50)]))
    records, _, truncated = _load_records(f)
    assert len(records) == 5 and truncated is True


def test_load_pathological_line_is_dropped_not_raised(tmp_path: Path) -> None:
    f = tmp_path / "bad.jsonl"
    f.write_text('{"a":1}\n{"broken":\n{"b":2}\n')  # incomplete middle line
    records, dropped, _ = _load_records(f)
    assert records == [{"a": 1}, {"b": 2}] and dropped == 1


async def test_tool_reports_truncation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(query_json_tool, "MAX_QUERY_RECORDS", 2)
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke({"path": "inbox.jsonl"}, config=CONFIG)
    assert "truncated" in out


# --- tool end-to-end (mount mocked) ------------------------------------------ #


async def test_tool_filter_project(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {
                "path": "inbox.jsonl",
                "where": [
                    {"field": "from", "op": "contains", "value": "github"},
                    {"field": "isRead", "op": "is_false"},
                ],
                "fields": ["subject"],
            },
            config=CONFIG,
        )
    assert json.loads(out) == {"subject": "PR merged"}  # single match, one JSONL line


async def test_tool_count_only(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {
                "path": "inbox.jsonl",
                "where": [{"field": "from", "op": "contains", "value": "github"}],
                "count_only": True,
            },
            config=CONFIG,
        )
    assert json.loads(out) == {"count": 2}


async def test_tool_group_by_unknown_field_lists_available_fields(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "sender"}, config=CONFIG
        )
    assert out.startswith("Error: no such field(s) in inbox.jsonl: sender.")
    assert "Available fields: from, isRead, labels, subject, threadId, time" in out


async def test_tool_project_unknown_field_lists_available_fields(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "fields": ["nope", "nah"]}, config=CONFIG
        )
    assert out.startswith("Error: no such field(s) in inbox.jsonl: nah, nope.")
    assert "from" in out


async def test_tool_available_fields_listing_is_capped(tmp_path: Path) -> None:
    wide = {f"f{i:02d}": i for i in range(55)}
    with _mock_resolve(_jsonl(tmp_path, records=[wide])):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "sender"}, config=CONFIG
        )
    assert "f49" in out
    assert "f50" not in out


async def test_tool_exists_probe_on_absent_field_is_not_an_error(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {
                "path": "inbox.jsonl",
                "where": [{"field": "draftId", "op": "exists"}],
                "count_only": True,
            },
            config=CONFIG,
        )
    assert json.loads(out) == {"count": 0}


async def test_tool_exists_probe_under_any_still_matches_other_conditions(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {
                "path": "inbox.jsonl",
                "where": [
                    {"field": "from", "op": "equals", "value": "github"},
                    {"field": "draftId", "op": "exists"},
                ],
                "match": "any",
                "count_only": True,
            },
            config=CONFIG,
        )
    assert json.loads(out) == {"count": 2}


async def test_tool_unknown_field_on_truncated_input_names_loaded_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query_json_tool, "MAX_QUERY_RECORDS", 2)
    records = [{"from": "a"}, {"from": "b"}, {"from": "c", "draftId": "d1"}]
    with _mock_resolve(_jsonl(tmp_path, records=records)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "draftId"}, config=CONFIG
        )
    assert out == (
        "Error: no such field(s) in the loaded records: draftId. "
        "Available fields: from "
        "[input truncated (file too large): results may be incomplete]"
    )


async def test_tool_unknown_field_error_respects_the_output_budget(tmp_path: Path) -> None:
    wide = {"x" * 60_000: 1, "from": "a"}
    with _mock_resolve(_jsonl(tmp_path, records=[wide])):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "sender"}, config=CONFIG
        )
    header = "Error: no such field(s) in inbox.jsonl: sender. Available fields: "
    expected = (header + "from, " + "x" * 60_000)[:MAX_FILTER_OUTPUT_CHARS] + (
        f"\n\n[output truncated at {MAX_FILTER_OUTPUT_CHARS} chars: "
        "narrow the filter or lower limit]"
    )
    assert out == expected


async def test_tool_unknown_field_error_at_exact_budget_is_not_truncated(tmp_path: Path) -> None:
    header = "Error: no such field(s) in inbox.jsonl: sender. Available fields: "
    field = "x" * (MAX_FILTER_OUTPUT_CHARS - len(header))
    with _mock_resolve(_jsonl(tmp_path, records=[{field: 1}])):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "sender"}, config=CONFIG
        )
    assert out == header + field


async def test_tool_filter_unknown_field_lists_available_fields(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {
                "path": "inbox.jsonl",
                "where": [{"field": "sender", "op": "equals", "value": "ana@example.com"}],
            },
            config=CONFIG,
        )
    assert out.startswith("Error: no such field(s) in inbox.jsonl: sender.")
    assert "from" in out


async def test_tool_unknown_field_on_empty_file_stays_no_matches(tmp_path: Path) -> None:
    empty = tmp_path / "inbox.jsonl"
    empty.write_text("")
    with _mock_resolve(empty):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "sender"}, config=CONFIG
        )
    assert out == "(no matches)"


async def test_tool_no_matches(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {
                "path": "inbox.jsonl",
                "where": [{"field": "from", "op": "equals", "value": "nobody"}],
            },
            config=CONFIG,
        )
    assert out == "(no matches)"


async def test_tool_rejects_unknown_op(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "where": [{"field": "from", "op": "regex", "value": "x"}]},
            config=CONFIG,
        )
    assert "unknown filter op" in out


async def test_tool_rejects_bad_match(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke({"path": "inbox.jsonl", "match": "some"}, config=CONFIG)
    assert "match must be" in out


async def test_tool_root_path_rejected() -> None:
    out = await query_json.ainvoke({"path": "/workspace"}, config=CONFIG)
    assert out.startswith("Error:") and out.strip() != "Error:"


async def test_tool_file_not_found() -> None:
    with patch.object(
        query_json_tool, "resolve_user_file", AsyncMock(side_effect=FileNotFoundError("x"))
    ):
        out = await query_json.ainvoke({"path": "x.jsonl"}, config=CONFIG)
    assert out.startswith("Error: file not found")


# --- correctness-fix regressions (brutal) ------------------------------------ #


def test_group_count_by_list_field_does_not_crash() -> None:
    # Gmail `labels` is a list -> was TypeError: unhashable type: 'list'.
    recs: list[JSONRecord] = [{"labels": ["A", "B"]}, {"labels": ["A", "B"]}, {"labels": ["C"]}]
    out = _apply_query(
        recs,
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by="labels",
        ),
    )
    assert {"value": ["A", "B"], "count": 2} in out
    assert {"value": ["C"], "count": 1} in out


def test_unique_by_list_field_does_not_crash() -> None:
    recs: list[JSONRecord] = [{"t": ["x"]}, {"t": ["x"]}, {"t": ["y"]}]
    out = _apply_query(
        recs,
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by=None,
            order="desc",
            limit=50,
            count_only=False,
            unique_by="t",
            group_count_by=None,
        ),
    )
    assert isinstance(out, list)
    assert [r["t"] for r in out] == [["x"], ["y"]]


def test_sort_mixed_types_does_not_crash() -> None:
    # A field that is int in some records and str in others -> was TypeError.
    recs: list[JSONRecord] = [{"s": 5}, {"s": "high"}, {"s": None}, {"s": 2}]
    out = _apply_query(
        recs,
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by="s",
            order="asc",
            limit=50,
            count_only=False,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert isinstance(out, list)
    assert [r["s"] for r in out] == [None, 2, 5, "high"]  # type-ranked, no crash


@pytest.mark.parametrize("op", ["is_false", "is_true", "exists"])
def test_missing_field_is_neither_true_nor_false(op: str) -> None:
    # is_false previously matched a record that simply lacked the field.
    assert _match_condition({}, _Condition(field="read", op=op)) is False


def test_is_false_matches_explicit_false_only() -> None:
    assert _match_condition({"read": False}, _Condition(field="read", op="is_false")) is True
    assert _match_condition({"read": True}, _Condition(field="read", op="is_false")) is False


def test_contains_none_value_no_spurious_match() -> None:
    # value=None must not become the literal 'none' and match text containing 'none'.
    assert (
        _match_condition(
            {"body": "error: none found"}, _Condition(field="body", op="contains", value=None)
        )
        is False
    )


def test_limit_zero_returns_empty() -> None:
    out = _apply_query(
        [{"a": 1}, {"a": 2}],
        _Query(
            where=[],
            match="all",
            fields=None,
            sort_by=None,
            order="desc",
            limit=0,
            count_only=False,
            unique_by=None,
            group_count_by=None,
        ),
    )
    assert out == []


def test_large_array_truncation_signals_truncated_not_all_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A JSON array cut off by the byte cap must signal truncation, not silently
    # reinterpret as JSONL and report every line as 'unparseable'.
    monkeypatch.setattr(query_json_tool, "MAX_QUERY_INPUT_BYTES", 40)
    f = tmp_path / "arr.json"
    f.write_text(json.dumps([{"n": i} for i in range(100)]))
    records, dropped, truncated = _load_records(f)
    assert records == [] and truncated is True and dropped == 0


async def test_tool_group_count_by_labels_end_to_end(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "group_count_by": "labels"}, config=CONFIG
        )
    assert "count" in out and "Error" not in out  # list-valued group key, no crash


async def test_tool_sorts_by_field_in_the_requested_order(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "sort_by": "time", "order": "asc", "fields": ["time"]},
            config=CONFIG,
        )
    assert [json.loads(line)["time"] for line in out.splitlines()] == [
        "2026-06-01",
        "2026-06-02",
        "2026-06-03",
    ]


async def test_tool_defaults_to_newest_first(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "sort_by": "time", "fields": ["time"]}, config=CONFIG
        )
    assert [json.loads(line)["time"] for line in out.splitlines()] == [
        "2026-06-03",
        "2026-06-02",
        "2026-06-01",
    ]


async def test_tool_dedupes_by_field(tmp_path: Path) -> None:
    with _mock_resolve(_jsonl(tmp_path)):
        out = await query_json.ainvoke(
            {"path": "inbox.jsonl", "unique_by": "threadId", "fields": ["threadId"]},
            config=CONFIG,
        )
    assert [json.loads(line)["threadId"] for line in out.splitlines()] == ["t1", "t2"]


def test_an_array_after_blank_lines_is_read_as_an_array(tmp_path: Path) -> None:
    target = tmp_path / "rows.json"
    target.write_text('\n  [\n  {"a": 1},\n  {"a": 2}\n]')
    assert _load_records(target) == ([{"a": 1}, {"a": 2}], 0, False)


async def test_query_json_unwraps_single_line_and_pretty_enveloped_json_files(
    tmp_path: Path,
) -> None:
    envelope = {
        "data": {
            "issues": [
                {"identifier": "GAIA-1", "title": "Auth bug", "priority": 1},
                {"identifier": "GAIA-2", "title": "Docs polish", "priority": 3},
            ],
            "page_info": {"hasNextPage": False},
        },
        "error": None,
        "successful": True,
    }
    single_line = tmp_path / "linear_single.jsonl"
    single_line.write_text(json.dumps(envelope))
    pretty = tmp_path / "linear_pretty.json"
    pretty.write_text(json.dumps(envelope, indent=2))

    for file_path in (single_line, pretty):
        with _mock_resolve(file_path):
            out = await query_json.ainvoke(
                {
                    "path": file_path.name,
                    "where": [{"field": "priority", "op": "equals", "value": 1}],
                    "fields": ["identifier", "title"],
                },
                config=CONFIG,
            )
        assert "Error" not in out
        assert json.loads(out) == {"identifier": "GAIA-1", "title": "Auth bug"}


def test_load_records_keeps_plain_single_object_unchanged(tmp_path: Path) -> None:
    target = tmp_path / "plain.jsonl"
    target.write_text(json.dumps({"id": "u1", "status": "ok"}))
    assert _load_records(target) == ([{"id": "u1", "status": "ok"}], 0, False)
