"""Behavior tests for app.agents.tools.desktop_tools.

Locks: desktop-only gating (a non-desktop source is refused with the
not-desktop error), the user context guard, the bridge outcome shapes
(error strings for the LLM on failure), screenshot persistence with graceful
degradation when the workspace write fails, and the window list formatting.
"""

from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool, StructuredTool
import pytest
import time_machine

from app.agents.llm.image_codec import InlineImage
from app.agents.llm.multimodal import ContentBlock
from app.agents.tools.desktop_tools import (
    _MISSING_CONTEXT_ERROR,
    _NOT_DESKTOP_ERROR,
    list_windows,
    open_app,
    open_url,
    read_clipboard,
    take_screenshot,
    write_clipboard,
)
from app.constants.log_tags import LogTag
from app.services.desktop.bridge import DesktopToolOutcome
from tests.helpers import last_await
from tests.tool_helpers import tool_coroutine

MODULE = "app.agents.tools.desktop_tools"

USER_ID = "user-1"


def _config(source: str = "desktop") -> dict[str, Any]:
    return {
        "configurable": {
            "conversation_source": source,
            "user_id": USER_ID,
            "conversation_id": "conv-1",
        }
    }


def _desktop_config() -> dict[str, Any]:
    return _config("desktop")


async def _screenshot(query: str) -> str | list[ContentBlock]:
    """Run take_screenshot from a desktop conversation."""
    run = cast(StructuredTool, take_screenshot).coroutine
    assert run is not None
    result: str | list[ContentBlock] = await run(config=_desktop_config(), query=query)
    return result


class TestDesktopGating:
    async def test_non_desktop_source_is_refused(self) -> None:
        with patch(f"{MODULE}.request_desktop_action", AsyncMock()) as action:
            result = await tool_coroutine(read_clipboard, str)(config=_config("web"))

        assert result == _NOT_DESKTOP_ERROR
        assert result.startswith("Error: ")
        action.assert_not_called()

    async def test_missing_user_id_is_refused(self) -> None:
        config = _desktop_config()
        config["configurable"].pop("user_id")
        with (
            patch(f"{MODULE}.request_desktop_action", AsyncMock()) as action,
            patch(f"{MODULE}.log") as logger,
        ):
            result = await tool_coroutine(read_clipboard, str)(config=config)

        assert result == _MISSING_CONTEXT_ERROR
        assert result.startswith("Error: ")
        logger.warning.assert_called_once_with(
            f"{LogTag.TOOL} Desktop tool missing user_id in config", tool_name="read_clipboard"
        )
        action.assert_not_called()


class TestReadClipboard:
    async def test_happy_path_returns_the_text(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=True, data={"text": "copied!"})),
        ):
            result = await tool_coroutine(read_clipboard, str)(config=_desktop_config())

        assert result == "Clipboard contents:\ncopied!"

    async def test_empty_clipboard_is_reported(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=True, data={"text": ""})),
        ):
            result = await tool_coroutine(read_clipboard, str)(config=_desktop_config())

        assert result == "The clipboard is empty (or contains non-text content)."

    async def test_bridge_failure_returns_an_error_string(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=False, error="app not open")),
        ):
            result = await tool_coroutine(read_clipboard, str)(config=_desktop_config())

        assert result == "Error: could not read the clipboard: app not open"


class TestWriteClipboard:
    async def test_happy_path(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=True)),
        ) as action:
            result = await tool_coroutine(write_clipboard, str)(config=_desktop_config(), text="hi")

        assert result == "Copied to the user's clipboard."
        action.assert_awaited_once()
        assert last_await(action).kwargs["tool"] == "write_clipboard"
        assert last_await(action).kwargs["params"] == {"text": "hi"}

    async def test_failure_returns_an_error_string(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=False, error="nope")),
        ):
            result = await tool_coroutine(write_clipboard, str)(config=_desktop_config(), text="hi")

        assert result == "Error: could not write to the clipboard: nope"


class TestOpenApp:
    async def test_happy_path(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=True)),
        ):
            result = await tool_coroutine(open_app, str)(
                config=_desktop_config(), app_name="Safari"
            )

        assert result == "Opened Safari on the user's computer."

    async def test_failure_names_the_app(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=False, error="no such app")),
        ):
            result = await tool_coroutine(open_app, str)(
                config=_desktop_config(), app_name="Safari"
            )

        assert result == "Error: could not open 'Safari': no such app"


class TestOpenUrl:
    async def test_happy_path(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=True)),
        ):
            result = await tool_coroutine(open_url, str)(
                config=_desktop_config(), url="https://gaia.local"
            )

        assert result == "Opened https://gaia.local in the user's default browser."

    async def test_failure_returns_an_error_string(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=False, error="blocked")),
        ):
            result = await tool_coroutine(open_url, str)(
                config=_desktop_config(), url="https://gaia.local"
            )

        assert result == "Error: could not open the URL: blocked"


class TestListWindows:
    async def test_formats_windows_with_fallbacks(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(
                return_value=DesktopToolOutcome(
                    ok=True,
                    data={
                        "windows": [
                            {"app": "Safari", "title": "GAIA"},
                            {"app": "Notes", "title": None},
                            {"title": "Untitled doc"},
                        ]
                    },
                )
            ),
        ):
            result = await tool_coroutine(list_windows, str)(config=_desktop_config())

        assert "- Safari: GAIA" in result
        assert "- Notes: (untitled)" in result
        assert "- Unknown app: Untitled doc" in result

    async def test_no_windows_is_reported(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=True, data={"windows": []})),
        ):
            result = await tool_coroutine(list_windows, str)(config=_desktop_config())

        assert result == "No open windows were reported."

    async def test_failure_returns_an_error_string(self) -> None:
        with patch(
            f"{MODULE}.request_desktop_action",
            AsyncMock(return_value=DesktopToolOutcome(ok=False, error="bridge down")),
        ):
            result = await tool_coroutine(list_windows, str)(config=_desktop_config())

        assert result == "Error: could not list windows: bridge down"


class TestTakeScreenshot:
    def _image(self) -> InlineImage:
        return InlineImage(data=b"png-bytes", base64="cG5n", mime_type="image/png")

    @time_machine.travel(datetime(2026, 10, 1, 9, tzinfo=UTC), tick=False)
    async def test_happy_path_returns_text_and_image_blocks(self) -> None:
        writer = MagicMock()
        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock(return_value=writer)),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(
                    return_value=DesktopToolOutcome(
                        ok=True,
                        data={
                            "image_b64": "cG5n",
                            "thumbnail_b64": "dGh1bWI=",
                            "width": 800,
                            "height": 600,
                        },
                    )
                ),
            ),
            patch(
                f"{MODULE}.ImageCodec.from_base64", AsyncMock(return_value=self._image())
            ) as codec,
            patch(
                f"{MODULE}.write_session_file",
                AsyncMock(return_value=("", "/workspace/screenshots/shot.png")),
            ) as save,
        ):
            result = await _screenshot("find the bug")

        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0]["type"] == "text"
        assert "saved to /workspace/screenshots/shot.png" in result[0]["text"]
        assert "find the bug" in result[0]["text"]
        assert result[1]["type"] == "image"
        codec.assert_awaited_once_with("cG5n")
        save.assert_awaited_once()
        # The thumbnail card was streamed for the UI.
        streamed = [
            c.args[0]["tool_data"] for c in writer.call_args_list if "tool_data" in c.args[0]
        ]
        assert streamed == [
            {
                "tool_name": "screenshot_data",
                "data": {
                    "thumbnail": "data:image/jpeg;base64,dGh1bWI=",
                    "width": 800,
                    "height": 600,
                },
                "timestamp": "2026-10-01T09:00:00+00:00",
            }
        ]

    async def test_a_screenshot_that_could_not_be_saved_says_answer_from_it_now(self) -> None:
        """A screenshot that never reached the workspace can't be re-read, so the note must tell the model to answer from the pixels in front of it."""
        writer = MagicMock()
        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock(return_value=writer)),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(
                    return_value=DesktopToolOutcome(
                        ok=True,
                        data={"image_b64": "cG5n", "width": 800, "height": 600},
                    )
                ),
            ),
            patch(f"{MODULE}.ImageCodec.from_base64", AsyncMock(return_value=self._image())),
            patch(f"{MODULE}.write_session_file", AsyncMock(side_effect=RuntimeError("no jfs"))),
        ):
            result = await _screenshot("find the bug")

        # The note is pinned by the sentence it forms, not by containment: a
        # padded or re-cased variant still "contains" the original substring.
        assert isinstance(result, list)
        assert result[0]["text"].startswith(
            "Screenshot of the user's screen, not saved to the workspace, so it cannot "
            "be re-read later, answer from it now. Looking for: find the bug"
        )

    async def test_failed_bridge_returns_an_error_string(self) -> None:
        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock()),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(return_value=DesktopToolOutcome(ok=False, error="no permission")),
            ),
        ):
            result = await _screenshot("look")

        assert result == "Error: could not capture the screen: no permission"

    async def test_missing_image_data_is_reported(self) -> None:
        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock()),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(return_value=DesktopToolOutcome(ok=True, data={"image_b64": None})),
            ),
        ):
            result = await _screenshot("look")

        assert result == "Error: could not capture the screen: the desktop app returned no image."

    async def test_empty_outcome_data_is_an_unknown_error(self) -> None:
        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock()),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(return_value=DesktopToolOutcome(ok=True, data={})),
            ),
        ):
            result = await _screenshot("look")

        assert result == "Error: could not capture the screen: unknown error"

    async def test_invalid_image_data_returns_an_error_string(self) -> None:
        from app.agents.llm.image_codec import InvalidImageError

        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock()),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(return_value=DesktopToolOutcome(ok=True, data={"image_b64": "garbage"})),
            ),
            patch(
                f"{MODULE}.ImageCodec.from_base64", AsyncMock(side_effect=InvalidImageError("bad"))
            ),
        ):
            result = await _screenshot("look")

        assert isinstance(result, str)
        assert result.startswith("Error: could not read the captured screen")

    async def test_workspace_save_failure_still_returns_the_pixels(self) -> None:
        with (
            patch(f"{MODULE}.current_stream_writer", MagicMock()),
            patch(
                f"{MODULE}.request_desktop_action",
                AsyncMock(return_value=DesktopToolOutcome(ok=True, data={"image_b64": "cG5n"})),
            ),
            patch(f"{MODULE}.ImageCodec.from_base64", AsyncMock(return_value=self._image())),
            patch(f"{MODULE}.write_session_file", AsyncMock(side_effect=OSError("no jfs"))),
        ):
            result = await _screenshot("look")

        assert isinstance(result, list)
        assert result[0]["type"] == "text"
        assert "not saved to the workspace" in result[0]["text"]
        assert result[1]["type"] == "image"


@pytest.mark.parametrize(
    ("desktop_tool", "args", "failure"),
    [
        (read_clipboard, {}, "read the clipboard"),
        (write_clipboard, {"text": "x"}, "write to the clipboard"),
        (open_app, {"app_name": "Safari"}, "open 'Safari'"),
        (open_url, {"url": "https://example.com"}, "open the URL"),
        (list_windows, {}, "list windows"),
    ],
)
async def test_a_failure_the_app_gave_no_reason_for_says_so(
    desktop_tool: BaseTool, args: dict[str, str], failure: str
) -> None:
    refused = AsyncMock(return_value=DesktopToolOutcome(ok=False))
    with patch(f"{MODULE}.request_desktop_action", refused):
        said = await tool_coroutine(desktop_tool, str)(config=_desktop_config(), **args)
    assert said == f"Error: could not {failure}: unknown error"
