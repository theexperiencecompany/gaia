"""fold_cards: a run's stream payloads fold into exactly the cards and image a client shows."""

from typing import cast

import pytest

from app.constants import summarization
from app.constants.chat import SUBAGENT_GROUP_TOOL_NAME, TOOL_CALLS_CARD
from app.constants.hil import APPROVAL_REQUEST_TOOL_NAME
from app.constants.openui_artifacts import ARTIFACT_DONE_EVENT
from app.constants.summarization import MAX_OUTPUT_CHARS
from app.models.connector_terminal import ConnectorTerminal
from app.models.conversation_frame_models import (
    ArtifactDeltaEvent,
    ImageEvent,
    ReasoningEvent,
    StreamPayload,
    SubagentEndEvent,
    SubagentStartEvent,
    TodoProgressEvent,
    ToolDataEvent,
    ToolOutputEvent,
)
from app.models.openui_artifact_models import ArtifactDelta, ArtifactKind
from app.models.stream_events import (
    ReasoningPayload,
    SubagentEndPayload,
    SubagentStartPayload,
    ToolOutputPayload,
)
from app.services.conversation.tool_cards import (
    MCP_APP_CARD,
    REASONING_STEP,
    TODO_PROGRESS_CARD,
    FoldedCards,
    coalesced_thinking,
    dropped_outputs,
    fold_cards,
)
from app.services.conversation.tool_timeline import tool_timeline
from shared.py.conversation_wire import ImageData, ToolDataEntry

STARTED_AT = "2026-11-14T10:00:00+00:00"


def card(tool_name: str, data: object, **extra: str) -> ToolDataEntry:
    return cast(ToolDataEntry, {"tool_name": tool_name, "data": data, **extra})


def approval(approval_id: str, summary: str) -> ToolDataEvent:
    return ToolDataEvent(
        tool_data=card(APPROVAL_REQUEST_TOOL_NAME, {"approval_id": approval_id, "summary": summary})
    )


def start(subagent_id: str, parent: str | None = None) -> SubagentStartEvent:
    return SubagentStartEvent(
        subagent_start=SubagentStartPayload(
            subagent_id=subagent_id,
            subagent_name=f"{subagent_id}-name",
            subagent="gmail",
            agent_type="spawned",
            started_at=STARTED_AT,
            icon_url="https://icon",
            tool_category="mail",
            parent_subagent_id=parent,
        )
    )


def group(subagent_id: str, **changes: object) -> dict[str, object]:
    return {
        "subagent_id": subagent_id,
        "subagent": "gmail",
        "subagent_name": f"{subagent_id}-name",
        "agent_type": "spawned",
        "started_at": STARTED_AT,
        "icon_url": "https://icon",
        "tool_category": "mail",
        "tool_calls": [],
        "duration_ms": None,
        "token_count": None,
        "completed_at": None,
        "nested_subagents": [],
        **changes,
    }


def group_card(data: dict[str, object]) -> ToolDataEntry:
    return card(SUBAGENT_GROUP_TOOL_NAME, data, tool_category="subagent", timestamp=STARTED_AT)


def thinking(content: str) -> dict[str, object]:
    return {
        "tool_name": REASONING_STEP,
        "tool_category": REASONING_STEP,
        "message": "",
        "reasoning": content,
    }


def reasoning(content: str, subagent_id: str | None = None) -> ReasoningEvent:
    return ReasoningEvent(reasoning=ReasoningPayload(content=content, subagent_id=subagent_id))


def output(tool_call_id: str, text: str, subagent_id: str | None = None) -> ToolOutputEvent:
    return ToolOutputEvent(
        tool_output=ToolOutputPayload(
            tool_call_id=tool_call_id, output=text, subagent_id=subagent_id
        )
    )


def test_cards_fold_in_order_onto_a_seed_left_untouched() -> None:
    seed = [card("search", {"q": "a"})]
    shown = card("weather", {"city": "Pune"})
    folded = fold_cards([ToolDataEvent(tool_data=shown)], seed)
    assert folded == FoldedCards(
        tool_data=(card("search", {"q": "a"}), card("weather", {"city": "Pune"}))
    )
    folded.tool_data[0]["data"]["q"] = "changed"
    assert seed == [card("search", {"q": "a"})]


def test_an_approvals_later_frame_replaces_its_card_in_place() -> None:
    folded = fold_cards(
        [
            approval("a1", "first"),
            ToolDataEvent(tool_data=card("search", {"approval_id": "a1"})),
            approval("a2", "other"),
            approval("a1", "decided"),
        ]
    )
    assert folded.tool_data == (
        card(APPROVAL_REQUEST_TOOL_NAME, {"approval_id": "a1", "summary": "decided"}),
        card("search", {"approval_id": "a1"}),
        card(APPROVAL_REQUEST_TOOL_NAME, {"approval_id": "a2", "summary": "other"}),
    )


def test_a_subagents_tool_call_lands_in_its_group_and_its_other_cards_stand_alone() -> None:
    call = {"tool_call_id": "c1", "tool_name": "gmail_send"}
    own = card("weather", {"city": "Pune"}, subagent_id="s1")
    folded = fold_cards(
        [
            start("s1"),
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, call, subagent_id="s1")),
            ToolDataEvent(tool_data=own),
        ]
    )
    assert folded.tool_data == (group_card(group("s1", tool_calls=[call])), own)


def test_an_output_fills_the_card_of_its_call_and_an_mcp_apps_tool_result() -> None:
    folded = fold_cards(
        [
            ToolDataEvent(tool_data=card("search", {"tool_call_id": "c1"})),
            ToolDataEvent(tool_data=card(MCP_APP_CARD, {"tool_call_id": "c2"})),
            ToolDataEvent(tool_data=card("plain", "not a dict")),
            output("c1", "found"),
            output("c2", "<html>"),
            output("c9", "nobody's"),
        ]
    )
    assert folded.tool_data == (
        card("search", {"tool_call_id": "c1", "output": "found"}),
        card(MCP_APP_CARD, {"tool_call_id": "c2", "tool_result": "<html>"}),
        card("plain", "not a dict"),
    )


def test_a_connector_calls_terminal_rides_its_call_in_a_group_or_alone() -> None:
    terminal = ConnectorTerminal(command="gh api user", stdout="{}", stderr="", exit_code=0)
    ran = ToolOutputEvent(
        tool_output=ToolOutputPayload(tool_call_id="c1", output="ok", terminal=terminal)
    )
    shown = {**terminal.model_dump()}
    alone = fold_cards(
        [ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c1"})), ran]
    )
    assert alone.tool_data == (
        card(TOOL_CALLS_CARD, {"tool_call_id": "c1", "output": "ok", "terminal": shown}),
    )

    in_group = fold_cards(
        [
            start("s1"),
            ToolDataEvent(
                tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c1"}, subagent_id="s1")
            ),
            ToolOutputEvent(
                tool_output=ToolOutputPayload(
                    tool_call_id="c1", output="ok", terminal=terminal, subagent_id="s1"
                )
            ),
        ]
    )
    assert in_group.tool_data == (
        group_card(
            group("s1", tool_calls=[{"tool_call_id": "c1", "output": "ok", "terminal": shown}])
        ),
    )


def test_a_terminal_is_cut_with_the_output_and_dropped_past_retention() -> None:
    long = "x" * (MAX_OUTPUT_CHARS + 5)
    terminal = ConnectorTerminal(command="gh api user", stdout=long, stderr="e", exit_code=1)
    ran = ToolOutputEvent(
        tool_output=ToolOutputPayload(tool_call_id="c1", output="ok", terminal=terminal)
    )
    (kept,) = fold_cards(
        [ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c1"})), ran]
    ).tool_data
    stored = cast(dict[str, dict[str, object]], kept["data"])["terminal"]
    assert (stored["command"], stored["stdout"], stored["stderr"]) == (
        "gh api user",
        "x" * MAX_OUTPUT_CHARS,
        "e",
    )

    (gone,) = dropped_outputs([kept])
    emptied = cast(dict[str, dict[str, object]], gone["data"])["terminal"]
    assert (emptied["command"], emptied["stdout"], emptied["stderr"]) == ("gh api user", "", "")


def test_a_subagents_output_fills_only_its_own_call() -> None:
    first = {"tool_call_id": "c1", "tool_name": "a"}
    second = {"tool_call_id": "c2", "tool_name": "b"}
    folded = fold_cards(
        [
            start("s1"),
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, first, subagent_id="s1")),
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, second, subagent_id="s1")),
            ToolDataEvent(tool_data=card("search", {"tool_call_id": "c2"})),
            output("c2", "done", subagent_id="s1"),
        ]
    )
    assert folded.tool_data == (
        group_card(group("s1", tool_calls=[first, {**second, "output": "done"}])),
        card("search", {"tool_call_id": "c2"}),
    )


def test_thinking_merges_into_one_step_until_a_tool_call_follows_it() -> None:
    folded = fold_cards([reasoning("let me "), reasoning(""), reasoning("think")])
    assert folded.tool_data == (
        card(TOOL_CALLS_CARD, [thinking("let me think")], tool_category=REASONING_STEP),
    )
    after_a_call = fold_cards(
        [reasoning("plan")],
        [card(TOOL_CALLS_CARD, [{"tool_name": "search"}])],
    )
    assert after_a_call.tool_data == (
        card(TOOL_CALLS_CARD, [{"tool_name": "search"}]),
        card(TOOL_CALLS_CARD, [thinking("plan")], tool_category=REASONING_STEP),
    )


def test_a_subagents_thinking_lands_in_its_group() -> None:
    call = {"tool_call_id": "c1"}
    folded = fold_cards(
        [
            start("s1"),
            reasoning("first ", subagent_id="s1"),
            reasoning("thought", subagent_id="s1"),
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, call, subagent_id="s1")),
            reasoning("then", subagent_id="s1"),
            reasoning(" more", subagent_id="s1"),
        ]
    )
    assert folded.tool_data == (
        group_card(
            group("s1", tool_calls=[thinking("first thought"), call, thinking("then more")])
        ),
    )


def test_a_call_lands_in_the_group_that_holds_its_subagent_and_no_other() -> None:
    call = {"tool_call_id": "c1"}
    lookalike = card("search", {"subagent_id": "s2"})
    folded = fold_cards(
        [
            ToolDataEvent(tool_data=lookalike),
            start("s1"),
            start("child", parent="s1"),
            start("s2"),
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, call, subagent_id="s2")),
        ]
    )
    assert folded.tool_data == (
        lookalike,
        group_card(group("s1", nested_subagents=[group("child")])),
        group_card(group("s2", tool_calls=[call])),
    )


def test_a_nested_subagent_opens_and_ends_inside_its_parent() -> None:
    folded = fold_cards(
        [
            start("parent"),
            start("child", parent="parent"),
            start("orphan", parent="never-started"),
            SubagentEndEvent(
                subagent_end=SubagentEndPayload(
                    subagent_id="child", duration_ms=1500, token_count=7
                )
            ),
            SubagentEndEvent(
                subagent_end=SubagentEndPayload(subagent_id="parent", duration_ms=60000)
            ),
        ]
    )
    child = group(
        "child",
        duration_ms=1500,
        token_count=7,
        completed_at="2026-11-14T10:00:01.500000+00:00",
    )
    assert folded.tool_data == (
        group_card(
            group(
                "parent",
                duration_ms=60000,
                completed_at="2026-11-14T10:01:00+00:00",
                nested_subagents=[child],
            )
        ),
    )


def test_one_todo_card_leads_and_keeps_each_sources_newest_snapshot() -> None:
    folded = fold_cards(
        [
            ToolDataEvent(tool_data=card("search", {})),
            TodoProgressEvent(todo_progress={"todos": [1]}),
            TodoProgressEvent(todo_progress={"source": "s1", "todos": [2]}),
            TodoProgressEvent(todo_progress={"todos": [3]}),
        ]
    )
    assert folded.tool_data == (
        card(
            TODO_PROGRESS_CARD,
            {"executor": {"todos": [3]}, "s1": {"source": "s1", "todos": [2]}},
        ),
        card("search", {}),
    )


def test_the_last_image_made_is_the_runs_image() -> None:
    first, last = ImageData(url="https://a", prompt="a"), ImageData(url="https://b", prompt="b")
    folded = fold_cards([ImageEvent(image_data=first), ImageEvent(image_data=last)])
    assert folded == FoldedCards(image=last)


def draft(stream_id: str, text: str) -> ArtifactDeltaEvent:
    return ArtifactDeltaEvent(
        artifact_delta=ArtifactDelta(
            stream_id=stream_id, kind=ArtifactKind.REPORT, title="Q3", delta=text
        )
    )


def artifact(stream_id: str, status: str, **fields: str) -> dict[str, object]:
    return {"stream_id": stream_id, "kind": "report", "title": "Q3", "status": status, **fields}


def test_an_artifacts_draft_streams_into_one_card_that_its_done_frame_replaces() -> None:
    """Regression: the runtime merge dropped draft streaming, so the card appeared only once ready."""
    payloads: list[StreamPayload] = [
        draft("s1", "root = "),
        ToolDataEvent(tool_data=card("search", {"q": "a"})),
        draft("s1", "Artifact()"),
    ]
    streaming = fold_cards(payloads)
    done = ToolDataEvent(
        tool_data=card(ARTIFACT_DONE_EVENT, artifact("s1", "ready", artifact_id="a1"))
    )

    assert streaming.tool_data == (
        card(ARTIFACT_DONE_EVENT, artifact("s1", "streaming", program="root = Artifact()")),
        card("search", {"q": "a"}),
    )
    assert fold_cards([*payloads, done, draft("s1", "late")]).tool_data == (
        card(ARTIFACT_DONE_EVENT, artifact("s1", "ready", artifact_id="a1")),
        card("search", {"q": "a"}),
    )


def test_two_artifacts_stream_into_their_own_cards() -> None:
    folded = fold_cards([draft("s1", "a"), draft("s2", "b"), draft("s1", "c")])
    assert folded.tool_data == (
        card(ARTIFACT_DONE_EVENT, artifact("s1", "streaming", program="ac")),
        card(ARTIFACT_DONE_EVENT, artifact("s2", "streaming", program="b")),
    )


def test_only_an_approval_or_artifact_card_is_replaced_by_its_id() -> None:
    cards = [
        card("search", {"approval_id": "a1"}),
        card("search", {"approval_id": "a1"}),
        card("weather", {"stream_id": "s1"}),
        card("weather", {"stream_id": "s1"}),
    ]
    folded = fold_cards([ToolDataEvent(tool_data=shown) for shown in cards])
    assert folded.tool_data == tuple(cards)


def thought(text: str, **extra: str) -> ToolDataEntry:
    """One thinking card as logs written before blocks were merged stored them: one per token."""
    step = {"tool_name": REASONING_STEP, "tool_category": REASONING_STEP, "message": ""}
    return card(TOOL_CALLS_CARD, {**step, "reasoning": text}, tool_category=REASONING_STEP, **extra)


def test_a_run_of_one_token_thinking_cards_becomes_one_card_with_their_text() -> None:
    search = card("search_results", {"q": "x"})
    call = card(TOOL_CALLS_CARD, {"tool_name": "LIST", "tool_call_id": "c1"})
    cards = [thought("The "), thought("user "), thought("asks"), call, thought("Now "), search]
    assert coalesced_thinking(cards) == (thought("The user asks"), call, thought("Now "), search)


def test_thinking_from_two_subagents_is_never_merged() -> None:
    cards = [thought("a", subagent_id="s1"), thought("b", subagent_id="s2"), thought("c")]
    assert coalesced_thinking(cards) == tuple(cards)


def test_merging_thinking_cards_leaves_the_timeline_they_fold_to_unchanged() -> None:
    call = card(TOOL_CALLS_CARD, {"tool_name": "LIST", "tool_call_id": "c1", "message": "Listing"})
    cards = [thought("The "), thought("user"), call, thought("Then "), thought("done")]
    assert tool_timeline(coalesced_thinking(cards)) == tool_timeline(cards)
    assert cards[0] == thought("The ")


def _thinks(text: str) -> dict[str, object]:
    return {"tool_name": REASONING_STEP, "tool_category": REASONING_STEP, "reasoning": text}


def test_thinking_inside_a_subagent_group_and_its_nested_groups_is_merged() -> None:
    call = {"tool_name": "LIST", "tool_call_id": "c1"}
    inner = {"subagent_id": "s2", "tool_calls": [_thinks("x"), _thinks("y")]}
    group = card(
        SUBAGENT_GROUP_TOOL_NAME,
        {
            "subagent_id": "s1",
            "tool_calls": [_thinks("a"), _thinks("b"), call, _thinks("c")],
            "nested_subagents": [inner],
        },
    )
    (merged,) = coalesced_thinking([group])
    assert merged["data"] == {
        "subagent_id": "s1",
        "tool_calls": [_thinks("ab"), call, _thinks("c")],
        "nested_subagents": [
            {"subagent_id": "s2", "tool_calls": [_thinks("xy")], "nested_subagents": []}
        ],
    }
    assert tool_timeline([merged]) == tool_timeline([group])


def test_only_a_tool_call_card_holding_one_thinking_step_is_merged() -> None:
    other = [card("search_results", {"reasoning": "a"}), card("search_results", {"reasoning": "b"})]
    listed = [card(TOOL_CALLS_CARD, [_thinks("a")]), card(TOOL_CALLS_CARD, [_thinks("b")])]
    assert coalesced_thinking(other) == tuple(other)
    assert coalesced_thinking(listed) == tuple(listed)


def test_thinking_after_a_subagent_group_is_kept_and_merged() -> None:
    group = card(SUBAGENT_GROUP_TOOL_NAME, {"subagent_id": "s1", "tool_calls": []})
    (kept, merged) = coalesced_thinking([group, thought("a"), thought("b")])
    assert kept["tool_name"] == SUBAGENT_GROUP_TOOL_NAME
    assert merged == thought("ab")


def _called(text: str) -> dict[str, object]:
    """Return the call a top-level tool call folds to once its output is text."""
    (shown,) = fold_cards(
        [ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c1"})), output("c1", text)]
    ).tool_data
    return cast(dict[str, object], shown["data"])


def test_an_output_at_the_models_limit_is_kept_whole() -> None:
    whole = "x" * MAX_OUTPUT_CHARS
    assert _called(whole) == {"tool_call_id": "c1", "output": whole}


@pytest.mark.regression
@pytest.mark.parametrize("past", [1, 4_000_000])
def test_an_output_past_the_models_limit_is_cut_to_it_and_names_its_full_length(past: int) -> None:
    text = "head" + "x" * (MAX_OUTPUT_CHARS - 4) + "t" * past
    assert _called(text) == {
        "tool_call_id": "c1",
        "output": text[:MAX_OUTPUT_CHARS],
        "output_original_length": MAX_OUTPUT_CHARS + past,
    }


@pytest.mark.regression
@pytest.mark.parametrize("glyph", ["é", "語", "🙂"])
def test_the_limit_counts_characters_and_never_splits_one(glyph: str) -> None:
    call = _called(glyph * (MAX_OUTPUT_CHARS + 5))
    assert call["output"] == glyph * MAX_OUTPUT_CHARS
    assert call["output_original_length"] == MAX_OUTPUT_CHARS + 5


@pytest.mark.regression
def test_a_subagents_output_is_cut_wherever_its_group_nests() -> None:
    long = "o" * (MAX_OUTPUT_CHARS + 7)
    folded = fold_cards(
        [
            start("s1"),
            start("s2", parent="s1"),
            ToolDataEvent(
                tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c1"}, subagent_id="s1")
            ),
            ToolDataEvent(
                tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c2"}, subagent_id="s2")
            ),
            output("c1", long, subagent_id="s1"),
            output("c2", long, subagent_id="s2"),
        ]
    )
    cut = {"output": "o" * MAX_OUTPUT_CHARS, "output_original_length": MAX_OUTPUT_CHARS + 7}
    inner = group("s2", tool_calls=[{"tool_call_id": "c2", **cut}])
    assert folded.tool_data == (
        group_card(
            group("s1", tool_calls=[{"tool_call_id": "c1", **cut}], nested_subagents=[inner])
        ),
    )


@pytest.mark.regression
def test_a_seed_card_stored_before_the_limit_is_cut_by_the_next_fold() -> None:
    stored = card(TOOL_CALLS_CARD, [{"tool_call_id": "c1", "output": "s" * (MAX_OUTPUT_CHARS + 1)}])
    (shown,) = fold_cards([], seed=[stored]).tool_data
    assert shown["data"] == [
        {
            "tool_call_id": "c1",
            "output": "s" * MAX_OUTPUT_CHARS,
            "output_original_length": MAX_OUTPUT_CHARS + 1,
        }
    ]


def test_folding_a_cut_card_again_changes_nothing() -> None:
    once = fold_cards(
        [
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": "c1"})),
            output("c1", "x" * (MAX_OUTPUT_CHARS + 9)),
        ]
    ).tool_data
    assert fold_cards([], seed=once).tool_data == once


def test_an_mcp_apps_tool_result_is_never_cut() -> None:
    result = "{" + "r" * (MAX_OUTPUT_CHARS + 1)
    (shown,) = fold_cards(
        [ToolDataEvent(tool_data=card(MCP_APP_CARD, {"tool_call_id": "c1"})), output("c1", result)]
    ).tool_data
    assert shown["data"] == {"tool_call_id": "c1", "tool_result": result}


def _subagent_calls(count: int, text: str) -> list[StreamPayload]:
    """Return a subagent's start and count calls in it, each returning text."""
    payloads: list[StreamPayload] = [start("s1")]
    for index in range(count):
        call_id = f"c{index}"
        payloads.append(
            ToolDataEvent(
                tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": call_id}, subagent_id="s1")
            )
        )
        payloads.append(output(call_id, text, subagent_id="s1"))
    return payloads


@pytest.mark.regression
def test_a_subagent_groups_calls_together_keep_at_most_one_cards_budget() -> None:
    full = MAX_OUTPUT_CHARS
    calls_in_budget = summarization.MAX_CARD_TEXT_CHARS // full
    (shown,) = fold_cards(_subagent_calls(calls_in_budget + 2, "o" * full)).tool_data
    calls = cast(list[dict[str, object]], cast(dict[str, object], shown["data"])["tool_calls"])
    assert [call["output"] for call in calls[:calls_in_budget]] == ["o" * full] * calls_in_budget
    assert [
        (call["output"], call["output_original_length"]) for call in calls[calls_in_budget:]
    ] == [("", full), ("", full)]


@pytest.mark.regression
def test_an_entrys_cards_together_keep_at_most_the_entry_budget() -> None:
    full = MAX_OUTPUT_CHARS
    cards_in_budget = summarization.MAX_ENTRY_TEXT_CHARS // full
    payloads: list[StreamPayload] = []
    for index in range(cards_in_budget + 1):
        payloads.append(
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, {"tool_call_id": f"c{index}"}))
        )
        payloads.append(output(f"c{index}", "o" * full))
    shown = fold_cards(payloads).tool_data
    kept = [cast(dict[str, object], each["data"]) for each in shown]
    assert (
        sum(len(cast(str, call["output"])) for call in kept) == summarization.MAX_ENTRY_TEXT_CHARS
    )
    assert kept[-1] == {
        "tool_call_id": f"c{cards_in_budget}",
        "output": "",
        "output_original_length": full,
    }


@pytest.mark.regression
def test_thinking_streamed_past_the_per_call_limit_is_kept_to_it() -> None:
    once = fold_cards([reasoning("t" * (MAX_OUTPUT_CHARS - 1))]).tool_data
    (shown,) = fold_cards([reasoning("t" * 5)], seed=once).tool_data
    assert shown["data"] == [thinking("t" * MAX_OUTPUT_CHARS)]


def test_a_cut_seeds_output_keeps_the_length_its_tool_returned() -> None:
    stored = card(
        TOOL_CALLS_CARD,
        {
            "tool_call_id": "c1",
            "output": "s" * MAX_OUTPUT_CHARS,
            "output_original_length": 9_000_000,
        },
    )
    cards = [stored] * (summarization.MAX_ENTRY_TEXT_CHARS // MAX_OUTPUT_CHARS + 1)
    *_, last = fold_cards([], seed=cards).tool_data
    assert last["data"] == {"tool_call_id": "c1", "output": "", "output_original_length": 9_000_000}


def test_dropping_outputs_removes_a_card_of_thinking_alone_and_keeps_a_card_that_was_empty() -> (
    None
):
    thought = card(TOOL_CALLS_CARD, [thinking("why")])
    empty = card(TOOL_CALLS_CARD, [], tool_category="gmail")
    assert dropped_outputs([thought, empty]) == (empty,)


def test_dropping_outputs_removes_a_legacy_card_of_one_thinking_step() -> None:
    assert dropped_outputs([card(TOOL_CALLS_CARD, thinking("why"))]) == ()


def test_thinking_past_a_spent_budget_leaves_no_empty_thinking_step() -> None:
    calls_in_budget = summarization.MAX_CARD_TEXT_CHARS // MAX_OUTPUT_CHARS
    payloads = [
        *_subagent_calls(calls_in_budget, "o" * MAX_OUTPUT_CHARS),
        reasoning("a late thought", subagent_id="s1"),
    ]
    (shown,) = fold_cards(payloads).tool_data
    calls = cast(list[dict[str, object]], cast(dict[str, object], shown["data"])["tool_calls"])
    assert [call["tool_call_id"] for call in calls] == [f"c{i}" for i in range(calls_in_budget)]


def test_a_failed_command_card_keeps_its_exit_code_and_failure() -> None:
    call = {"tool_name": "bash", "tool_call_id": "c1", "inputs": {"command": "false"}}
    failed = ToolOutputEvent(
        tool_output=ToolOutputPayload(
            tool_call_id="c1", output="exit_code: 1", exit_code=1, failed=True
        )
    )
    folded = fold_cards(
        [ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, call, tool_call_id="c1")), failed]
    )
    data = cast(dict[str, object], folded.tool_data[0]["data"])
    assert (data["exit_code"], data["failed"]) == (1, True)


def test_a_failed_command_card_carries_the_first_stderr_line() -> None:
    call = {"tool_name": "bash", "tool_call_id": "c1", "inputs": {"command": "false"}}
    failed = ToolOutputEvent(
        tool_output=ToolOutputPayload(
            tool_call_id="c1",
            output="exit_code: 1\n\nstderr:\nboom",
            exit_code=1,
            failed=True,
        )
    )
    folded = fold_cards(
        [ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, call, tool_call_id="c1")), failed]
    )
    data = cast(dict[str, object], folded.tool_data[0]["data"])
    assert data["failure_summary"] == "boom"


def test_a_clean_tool_output_adds_no_outcome_fields() -> None:
    call = {"tool_name": "read", "tool_call_id": "c1", "inputs": {}}
    folded = fold_cards(
        [
            ToolDataEvent(tool_data=card(TOOL_CALLS_CARD, call, tool_call_id="c1")),
            output("c1", "ok"),
        ]
    )
    data = cast(dict[str, object], folded.tool_data[0]["data"])
    assert "exit_code" not in data
    assert "failed" not in data
    assert "failure_summary" not in data
