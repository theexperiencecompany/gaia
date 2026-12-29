"""Structured offload marker helpers — round-trip and tolerance.

Pure unit tests (no I/O). Cover the read-side validators whose contracts must
agree: read_offload only guarantees path, so tools_for_offload must tolerate a
missing/unknown fmt (F1), and read_offload must never raise on a non-dict
additional_kwargs (F2).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Literal

from langchain_core.messages import ToolMessage
import pytest

from app.agents.workspace.offload import (
    OffloadInfo,
    extract_offload_records,
    mark_offload,
    read_offload,
    sniff_offload_fmt,
    tools_for_offload,
)
from app.constants.offload import GREP_TOOL_NAME, OFFLOAD_KEY, QUERY_JSON_TOOL_NAME
from tests.helpers import unchecked

INFO: OffloadInfo = {
    "path": "/w/x.jsonl",
    "bytes": 10,
    "fmt": "jsonl",
    "producer": "p",
    "records": 3,
}


def _msg(additional_kwargs: dict) -> ToolMessage:
    return ToolMessage(content="d", tool_call_id="1", name="t", additional_kwargs=additional_kwargs)


# --- mark_offload / read_offload --------------------------------------------- #


def test_mark_offload_is_non_mutating_and_round_trips() -> None:
    base: dict[str, object] = {"existing": 1}
    out = mark_offload(base, INFO)
    assert base == {"existing": 1}  # input untouched
    assert out[OFFLOAD_KEY] == INFO and out["existing"] == 1
    assert read_offload(_msg(out)) == INFO


def test_read_offload_absent_marker_is_none() -> None:
    assert read_offload(_msg({"other": 1})) is None


def test_read_offload_marker_without_path_is_none() -> None:
    assert read_offload(_msg({OFFLOAD_KEY: {"fmt": "jsonl"}})) is None


def test_read_offload_path_not_str_is_none() -> None:
    assert read_offload(_msg({OFFLOAD_KEY: {"path": 123}})) is None


def test_read_offload_non_dict_additional_kwargs_returns_none() -> None:
    # F2: must not raise AttributeError when additional_kwargs isn't a dict.
    assert read_offload(unchecked(SimpleNamespace(additional_kwargs="not-a-dict"))) is None
    assert read_offload(unchecked(SimpleNamespace(additional_kwargs=None))) is None
    assert read_offload(unchecked(SimpleNamespace())) is None


# --- tools_for_offload ------------------------------------------------------- #


@pytest.mark.parametrize("fmt", ["json", "jsonl"])
def test_tools_for_offload_structured_gets_jq_and_grep(fmt: Literal["json", "jsonl"]) -> None:
    assert tools_for_offload({**INFO, "fmt": fmt}) == [QUERY_JSON_TOOL_NAME, GREP_TOOL_NAME]


def test_tools_for_offload_text_gets_grep_only() -> None:
    assert tools_for_offload({**INFO, "fmt": "text"}) == [GREP_TOOL_NAME]


@pytest.mark.parametrize("fmt", ["csv", "", "JSON", "yaml"])
def test_tools_for_offload_unknown_fmt_gets_grep(fmt: str) -> None:
    marker: OffloadInfo = {**INFO, "fmt": unchecked(fmt)}  # outside the declared set
    assert tools_for_offload(marker) == [GREP_TOOL_NAME]


def test_tools_for_offload_missing_fmt_defaults_to_grep() -> None:
    # F1: a marker that only satisfied read_offload's `path` check must not KeyError.
    marker = unchecked({"path": "/w/x", "bytes": 1, "producer": "p", "records": None})  # no fmt
    assert tools_for_offload(marker) == [GREP_TOOL_NAME]


# --- sniff_offload_fmt ------------------------------------------------------- #


@pytest.mark.parametrize(
    "text,fmt",
    [
        ('[{"a":1}]', "json"),
        ('   [ {"a": 1} ]', "json"),
        ('{"a":1}\n{"b":2}', "jsonl"),
        ('{"a": 1}', "jsonl"),
        ("plain text\nmore text", "text"),
        ('{"a":1}\nnot json\n{"b":2}', "text"),  # not every sampled line is an object
        ("", "text"),
        ("42\n43", "text"),  # bare numbers are not objects
    ],
)
def test_sniff_offload_fmt(text: str, fmt: str) -> None:
    assert sniff_offload_fmt(text) == fmt


# --- extract_offload_records -------------------------------------------------- #


def test_extract_offload_records_unwraps_a_composio_envelope() -> None:
    text = (
        '{"data": {"fetched_count": 2, "messages": [{"id": "a"}, {"id": "b"}]},'
        ' "error": null, "successful": true}'
    )

    extracted = extract_offload_records(text)

    assert extracted is not None
    assert extracted.records == [{"id": "a"}, {"id": "b"}]
    assert extracted.metadata == {"error": None, "successful": True, "data.fetched_count": 2}


def test_extract_offload_records_ignores_leading_whitespace() -> None:
    extracted = extract_offload_records('\n  {"data": [{"id": "a"}]}')

    assert extracted is not None and extracted.records == [{"id": "a"}]


@pytest.mark.parametrize(
    "text",
    [
        '[{"a": 1}]',  # a top-level array is already queryable as-is
        '{"a": [{"x": 1}], "b": [{"y": 2}]}',  # two collections: no single record set
        '{"a": 1, "b": "c"}',  # no collection at all
        '{"a": [1, 2]}',  # a list of scalars is not records
        '{"a": []}',  # nothing to split out
        '{"a": 1}\n{"b": 2}',  # JSONL is already records
        "not json",
    ],
)
def test_extract_offload_records_declines_what_has_no_single_record_list(text: str) -> None:
    assert extract_offload_records(text) is None


@pytest.mark.parametrize(
    "payload, expected_records, expected_meta",
    [
        (
            {
                "data": {
                    "issues": [{"id": "1", "title": "Fix bug"}],
                    "page_info": {"hasNextPage": True, "endCursor": "c1"},
                },
                "error": None,
                "successful": True,
            },
            [{"id": "1", "title": "Fix bug"}],
            {
                "error": None,
                "successful": True,
                "data.page_info.hasNextPage": True,
                "data.page_info.endCursor": "c1",
            },
        ),
        (
            {
                "data": {
                    "assigned_issues": [{"id": 10, "title": "Add drive"}],
                    "assigned_prs": [],
                    "review_requests": [],
                    "notifications": [],
                },
                "error": None,
                "successful": True,
            },
            [{"id": 10, "title": "Add drive"}],
            {"error": None, "successful": True},
        ),
        (
            {
                "data": {
                    "results": [{"id": "p1", "object": "page"}],
                    "page_or_database": {},
                    "has_more": False,
                },
                "error": None,
                "successful": True,
            },
            [{"id": "p1", "object": "page"}],
            {"error": None, "successful": True, "data.has_more": False},
        ),
    ],
    ids=["pagination_dict_sibling", "empty_list_siblings", "empty_dict_sibling"],
)
def test_extract_offload_records_unwraps_real_envelopes_with_metadata_and_empty_siblings(
    payload: dict[str, object],
    expected_records: list[dict[str, object]],
    expected_meta: dict[str, object],
) -> None:
    import json

    extracted = extract_offload_records(json.dumps(payload))

    assert extracted is not None
    assert extracted.records == expected_records
    assert extracted.metadata == expected_meta
