"""Tests for app/helpers/message_helpers.py."""

from langchain_core.messages import SystemMessage
import pytest
import time_machine

from app.constants.chat import UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS, ConversationSource
from app.helpers.message_helpers import (
    _uploaded_file_lines,
    build_current_time_message,
    create_system_message,
    format_calendar_event_context,
    format_files_list,
    format_reply_context,
    format_tool_selection_message,
)
from app.models.calendar_models import GoogleCalendarEventDateTime
from app.models.message_models import FileData, SelectedCalendarEventData
from shared.py.conversation_wire import ReplyToMessageData


class TestBuildCurrentTimeMessage:
    @time_machine.travel("2026-03-04T09:30:00+00:00", tick=False)
    def test_states_the_utc_and_the_users_local_time_to_the_minute(self) -> None:
        message = build_current_time_message("Pacific/Honolulu")

        assert message.content == (
            "[Current UTC Time: Wednesday, March 04, 2026, 09:30 UTC]\n"
            "[User Local Time (Pacific/Honolulu): Tuesday, March 03, 2026, 23:30]"
        )

    @time_machine.travel("2026-03-04T09:30:00+00:00", tick=False)
    def test_a_zone_it_cannot_resolve_leaves_only_the_utc_line(self) -> None:
        message = build_current_time_message("Not/AZone")

        assert message.content == "[Current UTC Time: Wednesday, March 04, 2026, 09:30 UTC]"


# ---------------------------------------------------------------------------
# create_system_message
# ---------------------------------------------------------------------------


class TestCreateSystemMessage:
    """The main system prompt must be byte-identical across users/channels so implicit LLM caching hits."""

    def test_comms_agent_static_is_per_channel(self) -> None:
        """Different user_name must produce identical content on the same channel; different channels differ."""
        web_a = create_system_message(
            user_name="Foo", agent_type="comms", source=ConversationSource.WEB
        )
        web_b = create_system_message(
            user_name="Bar", agent_type="comms", source=ConversationSource.WEB
        )
        whatsapp = create_system_message(
            user_name="Foo", agent_type="comms", source=ConversationSource.WHATSAPP
        )
        assert isinstance(web_a, SystemMessage)
        assert web_a.content == web_b.content
        assert web_a.content != whatsapp.content
        # Output-format addenda are inline in the static per-channel prompt (web
        # has OpenUI, text-only has platform restrictions). Assert on the addendum
        # marker, not the fence literal: the base prompt names :::openui either way.
        assert "## Output Format (this app renders rich components)" in web_a.content
        assert "Platform Context" in whatsapp.content

    def test_executor_agent_is_static(self) -> None:
        msg_a = create_system_message(user_name="Bob", agent_type="executor")
        msg_b = create_system_message(user_name="Dana", agent_type="executor")
        assert isinstance(msg_a, SystemMessage)
        assert msg_a.content == msg_b.content
        assert len(msg_a.content) > 0

    def test_default_name_not_injected(self) -> None:
        msg = create_system_message(source=ConversationSource.WEB)
        # "there" used to be injected as user_name fallback; no longer.
        assert "{user_name}" not in msg.content

    def test_unknown_agent_type_defaults_to_comms(self) -> None:
        msg = create_system_message(
            user_name="X",
            agent_type="unknown",  # type: ignore[arg-type]  # out-of-Literal value exercises the unknown-agent branch
            source=ConversationSource.WEB,
        )
        comms = create_system_message(agent_type="comms", source=ConversationSource.WEB)
        assert isinstance(msg, SystemMessage)
        assert msg.content == comms.content

    def test_a_comms_prompt_without_its_surface_is_refused(self) -> None:
        with pytest.raises(ValueError) as refused:
            create_system_message(agent_type="comms")
        assert str(refused.value) == "a comms prompt needs the surface its reply is read on"


# ---------------------------------------------------------------------------
# format_tool_selection_message
# ---------------------------------------------------------------------------


class TestFormatToolSelectionMessage:
    def test_with_content(self) -> None:
        result = format_tool_selection_message(
            selected_tool="web_search",
            existing_content="Find info about AI",
            tool_category="search",
        )
        assert "Find info about AI" in result
        assert "Web Search" in result
        assert "TOOL SELECTION" in result
        assert "activate_integration" in result
        assert "handoff" not in result
        assert "subagent:" not in result

    def test_without_content(self) -> None:
        result = format_tool_selection_message(
            selected_tool="code_exec",
            existing_content="",
            tool_category="code",
        )
        assert "TOOL EXECUTION REQUEST" in result
        assert "Code Exec" in result

    def test_no_category(self) -> None:
        result = format_tool_selection_message(
            selected_tool="my_tool",
            existing_content="do something",
        )
        assert "general" in result


# ---------------------------------------------------------------------------
# format_workflow_execution_message
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# format_calendar_event_context
# ---------------------------------------------------------------------------


class TestFormatCalendarEventContext:
    def test_timed_event_with_content(self) -> None:
        event = SelectedCalendarEventData(
            id="ev1",
            summary="Team Standup",
            description="Daily sync",
            start=GoogleCalendarEventDateTime(dateTime="2024-01-01T09:00:00"),
            end=GoogleCalendarEventDateTime(dateTime="2024-01-01T09:30:00"),
            calendarTitle="Work",
        )
        result = format_calendar_event_context(event, "What should I prepare?")
        assert "Team Standup" in result
        assert "Work" in result
        assert "2024-01-01T09:00:00 to 2024-01-01T09:30:00" in result
        assert "What should I prepare?" in result

    def test_timed_event_without_bounds_reads_unknown(self) -> None:
        event = SelectedCalendarEventData(
            id="ev1b",
            summary="Standup",
            description="",
            start=GoogleCalendarEventDateTime(),
            end=GoogleCalendarEventDateTime(),
        )
        assert "Unknown to Unknown" in format_calendar_event_context(event)

    def test_all_day_event_without_a_date_reads_unknown_date(self) -> None:
        event = SelectedCalendarEventData(
            id="ev2b",
            summary="Holiday",
            description="",
            start=GoogleCalendarEventDateTime(),
            end=GoogleCalendarEventDateTime(),
            isAllDay=True,
        )
        assert "All day on Unknown date" in format_calendar_event_context(event)

    def test_all_day_event(self) -> None:
        event = SelectedCalendarEventData(
            id="ev2",
            summary="Holiday",
            description="",
            start=GoogleCalendarEventDateTime(date="2024-12-25"),
            end=GoogleCalendarEventDateTime(date="2024-12-26"),
            isAllDay=True,
        )
        result = format_calendar_event_context(event)
        assert "All day on 2024-12-25" in result

    def test_no_calendar_title(self) -> None:
        event = SelectedCalendarEventData(
            id="ev3",
            summary="Meeting",
            description="desc",
            start=GoogleCalendarEventDateTime(dateTime="2024-01-01T10:00:00"),
            end=GoogleCalendarEventDateTime(dateTime="2024-01-01T11:00:00"),
        )
        result = format_calendar_event_context(event)
        assert "Calendar:" not in result


# ---------------------------------------------------------------------------
# format_reply_context
# ---------------------------------------------------------------------------


class TestFormatReplyContext:
    def test_reply_to_user_message(self) -> None:
        reply = ReplyToMessageData(id="m1", content="I said this", role="user")
        result = format_reply_context(reply, "Actually, I meant something else")
        assert "their own" in result
        assert "I said this" in result

    def test_reply_to_bot_message(self) -> None:
        reply = ReplyToMessageData(id="m2", content="AI response", role="assistant")
        result = format_reply_context(reply)
        assert "your" in result
        assert "AI response" in result

    def test_no_existing_content(self) -> None:
        reply = ReplyToMessageData(id="m3", content="msg", role="user")
        result = format_reply_context(reply)
        assert result.startswith("[")


# ---------------------------------------------------------------------------
# format_files_list
# ---------------------------------------------------------------------------


class TestFormatFilesList:
    def test_no_files(self) -> None:
        assert format_files_list(None) == ""
        assert format_files_list([]) == ""

    @pytest.mark.parametrize("guide", [True, False])
    def test_an_agent_never_receives_the_blob_url(self, guide: bool) -> None:
        """Models get bytes (summaries, inline images), never a URL: a self-hosted blob URL is private."""
        url = "/api/v1/blobs/u1/file_f1_a.png"
        files = [
            FileData(fileId="f1", url=url, filename="a.png", description="a cat"),
            FileData(fileId="f2", url=url, filename="b.png", sandbox_path="/m/b.png"),
        ]
        assert url not in format_files_list(
            files, conversation_id="c1", include_processing_guide=guide
        )

    def test_empty_file_ids(self) -> None:
        files = [FileData(fileId="f1", url="u", filename="test.txt")]
        assert format_files_list(files, file_ids=[]) == ""

    def test_all_files(self) -> None:
        files = [
            FileData(fileId="f1", url="u1", filename="a.txt", sandbox_path="/mirrored/a.txt"),
            FileData(fileId="f2", url="u2", filename="b.pdf", sandbox_path="/mirrored/b.pdf"),
        ]
        result = format_files_list(files)
        assert "a.txt" in result
        assert "b.pdf" in result
        assert "user-uploaded/" in result

    def test_filtered_by_ids(self) -> None:
        files = [
            FileData(fileId="f1", url="u1", filename="a.txt"),
            FileData(fileId="f2", url="u2", filename="b.pdf"),
        ]
        result = format_files_list(files, file_ids=["f1"])
        assert "a.txt" in result
        assert "b.pdf" not in result

    def test_no_matching_ids(self) -> None:
        files = [FileData(fileId="f1", url="u", filename="a.txt")]
        assert format_files_list(files, file_ids=["f99"]) == ""

    def test_file_ids_none_returns_all(self) -> None:
        files = [FileData(fileId="f1", url="u", filename="a.txt")]
        result = format_files_list(files, file_ids=None)
        assert "a.txt" in result

    def test_conversation_id_in_path(self) -> None:
        files = [FileData(fileId="f1", url="u", filename="a.txt", sandbox_path="/mirrored/a.txt")]
        result = format_files_list(files, conversation_id="conv123")
        assert "/workspace/sessions/conv123/user-uploaded/a.txt" in result

    # sandbox_path is None when the JuiceFS mirror was unavailable; handing the agent a path anyway burned the recursion limit on a real .xlsx case.

    def test_omits_the_path_when_the_file_never_reached_the_workspace(self) -> None:
        files = [FileData(fileId="f1", url="u", filename="a.txt", sandbox_path=None)]
        result = format_files_list(files, conversation_id="conv123")
        assert "/workspace/sessions/conv123/user-uploaded/a.txt" not in result
        assert "a.txt" in result
        assert "search_uploaded_files" in result

    def test_drops_the_read_bash_guide_when_nothing_is_on_disk(self) -> None:
        files = [FileData(fileId="f1", url="u", filename="a.txt", description="a summary")]
        result = format_files_list(files, conversation_id="conv123")
        assert "Read the file at its path" not in result
        assert "copy into" not in result
        assert ".summary.md" not in result
        assert "a summary" in result

    def test_keeps_the_full_guide_when_a_file_is_on_disk(self) -> None:
        files = [
            FileData(
                fileId="f1",
                url="u",
                filename="a.txt",
                description="a summary",
                sandbox_path="/mirrored/a.txt",
            )
        ]
        result = format_files_list(files, conversation_id="conv123")
        assert "Read the file at its path" in result
        assert "/workspace/sessions/conv123/user-uploaded/a.txt.summary.md" in result


# ---------------------------------------------------------------------------
# _uploaded_file_lines
# ---------------------------------------------------------------------------


class TestUploadedFileLines:
    """One attachment's rendered lines; format_files_list only joins these."""

    @staticmethod
    def _file(**overrides: object) -> FileData:
        fields: dict[str, object] = {
            "fileId": "f1",
            "url": "u",
            "filename": "a.txt",
            "sandbox_path": "/mirrored/a.txt",
        }
        fields.update(overrides)
        return FileData(**fields)  # type: ignore[arg-type]  # overrides are typed per-field by FileData

    def test_a_run_with_no_conversation_uses_the_relative_upload_dir(self) -> None:
        entry = _uploaded_file_lines(self._file(), None, True)

        assert entry == (["- a.txt  (id: f1)  →  `./user-uploaded/a.txt`"], True)

    def test_a_file_that_never_reached_the_workspace_names_the_search_tool(self) -> None:
        entry = _uploaded_file_lines(self._file(sandbox_path=None), "conv1", True)

        assert entry == (
            ["- a.txt  (id: f1), not on disk, use `search_uploaded_files`"],
            False,
        )

    def test_a_summary_exactly_at_the_limit_is_kept_whole(self) -> None:
        summary = "s" * UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS
        entry = _uploaded_file_lines(self._file(description=summary), "conv1", True)

        assert entry == (
            [
                "- a.txt  (id: f1)  →  `/workspace/sessions/conv1/user-uploaded/a.txt`",
                f"    summary: {summary}",
                "    full summary: `/workspace/sessions/conv1/user-uploaded/a.txt.summary.md`",
            ],
            True,
        )

    def test_an_over_long_summary_is_cut_at_the_limit_with_no_dangling_space(self) -> None:
        """The cut often lands right after a space; leaving it in strands the ellipsis from the last word."""
        body = "s" * (UPLOADED_FILE_INLINE_SUMMARY_MAX_CHARS - 1)
        entry = _uploaded_file_lines(
            self._file(description=f"{body} tail-past-the-limit"), "conv1", True
        )

        assert entry == (
            [
                "- a.txt  (id: f1)  →  `/workspace/sessions/conv1/user-uploaded/a.txt`",
                f"    summary: {body}…",
                "    full summary: `/workspace/sessions/conv1/user-uploaded/a.txt.summary.md`",
            ],
            True,
        )

    def test_an_unsafe_filename_is_dropped_rather_than_rendered(self) -> None:
        assert _uploaded_file_lines(self._file(filename=".."), "conv1", True) is None
