"""Unit tests for app.agents.llm.vision.tool_media and the middleware wrapper.

describe_tool_media runs on every tool call in the agent loop, so its no-op
guards are load-bearing: a missed guard means a vision API call (and its latency
and cost) on every plain-text tool result. Its caching is equally load-bearing —
without it the same image is re-described on every turn, forever.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.llm.exceptions import LLMNotConfiguredError
from app.agents.llm.multimodal import has_media_blocks
from app.agents.llm.vision.tool_media import describe_tool_media
from app.agents.middleware.media import MediaDescriptionMiddleware
from app.constants.log_tags import LogTag
from app.constants.media import (
    MEDIA_DESCRIBE_FAILED,
    MEDIA_DESCRIPTIONS_KEY,
    MEDIA_VISION_NOT_CONFIGURED,
)
from tests.helpers import captured_wide_event, present

CONFIG: RunnableConfig = {
    "configurable": {"provider": "openrouter", "model": "some-model", "user_id": "user-1"}
}

_MOD = "app.agents.llm.vision.tool_media"


def _img(tag: str = "A") -> dict:
    return {"type": "image", "base64": f"BASE64-{tag}", "mime_type": "image/png"}


def _tool_msg(*blocks, name: str = "read", **kwargs) -> ToolMessage:
    content = list(blocks) if blocks else "plain text result"
    return ToolMessage(content=content, tool_call_id="c1", name=name, **kwargs)


def _patch_lane(
    *, can_see: bool, description: str | None = "A red login screen."
) -> tuple[Any, Any]:
    """Patch the two boundaries: the lane lookup and the vision API call."""
    return (
        patch(f"{_MOD}.model_can_view_images", AsyncMock(return_value=can_see)),
        patch(f"{_MOD}.describe_image", AsyncMock(return_value=description)),
    )


@pytest.mark.asyncio
class TestNoOpGuards:
    async def test_a_plain_text_result_is_not_described(self):
        """Runs on EVERY tool call; describing here would bill a vision call for every non-image result."""
        lane, vision = _patch_lane(can_see=False)
        with lane, vision as mock_vision:
            assert await describe_tool_media(_tool_msg(), CONFIG) is None
            mock_vision.assert_not_called()

    async def test_a_text_only_block_list_is_not_described(self):
        lane, vision = _patch_lane(can_see=False)
        with lane, vision as mock_vision:
            msg = _tool_msg({"type": "text", "text": "rows: 2"})
            assert await describe_tool_media(msg, CONFIG) is None
            mock_vision.assert_not_called()

    async def test_a_vision_capable_lane_is_not_described(self):
        """The model can see the pixels — prose would be wasted money and latency."""
        lane, vision = _patch_lane(can_see=True)
        with lane, vision as mock_vision:
            assert await describe_tool_media(_tool_msg(_img()), CONFIG) is None
            mock_vision.assert_not_called()

    async def test_an_already_described_message_is_not_described_again(self):
        """Idempotence. This is what stops a re-describe on every turn."""
        msg = _tool_msg(_img(), additional_kwargs={MEDIA_DESCRIPTIONS_KEY: ["already done"]})

        lane, vision = _patch_lane(can_see=False)
        with lane, vision as mock_vision:
            assert await describe_tool_media(msg, CONFIG) is None
            mock_vision.assert_not_called()

    async def test_the_lane_is_not_even_looked_up_for_a_result_without_media(self):
        """The media check must come first — the lane lookup can hit the network (OpenRouter catalog)."""
        with patch(f"{_MOD}.model_can_view_images", AsyncMock()) as mock_lane:
            await describe_tool_media(_tool_msg(), CONFIG)
            mock_lane.assert_not_called()


@pytest.mark.asyncio
class TestDescribing:
    async def test_the_description_is_cached_on_the_message(self):
        lane, vision = _patch_lane(can_see=False, description="A red login screen.")
        with lane, vision:
            out = await describe_tool_media(_tool_msg(_img()), CONFIG)

        assert out is not None
        assert out.additional_kwargs[MEDIA_DESCRIPTIONS_KEY] == ["A red login screen."]

    async def test_the_image_block_survives_so_the_thread_stays_portable(self):
        """If the user upgrades to a vision model mid-thread, the pixels must still be there."""
        lane, vision = _patch_lane(can_see=False)
        with lane, vision:
            out = await describe_tool_media(_tool_msg(_img()), CONFIG)

        assert has_media_blocks(present(out).content)

    async def test_every_image_gets_its_own_description_in_block_order(self):
        lane = patch(f"{_MOD}.model_can_view_images", AsyncMock(return_value=False))
        vision = patch(f"{_MOD}.describe_image", AsyncMock(side_effect=["first", "second"]))
        with lane, vision as mock_vision:
            out = await describe_tool_media(_tool_msg(_img("A"), _img("B")), CONFIG)

        assert present(out).additional_kwargs[MEDIA_DESCRIPTIONS_KEY] == ["first", "second"]
        assert [(c.args, c.kwargs["label"]) for c in mock_vision.call_args_list] == [
            (("BASE64-A", "image/png"), "tool_media_vision"),
            (("BASE64-B", "image/png"), "tool_media_vision"),
        ]

    async def test_the_original_message_is_not_mutated_in_place(self):
        msg = _tool_msg(_img())

        lane, vision = _patch_lane(can_see=False)
        with lane, vision:
            out = await describe_tool_media(msg, CONFIG)

        assert MEDIA_DESCRIPTIONS_KEY not in msg.additional_kwargs
        assert out is not msg

    async def test_existing_additional_kwargs_are_preserved(self):
        """Compaction and other middleware write here too — clobbering their keys would lose data."""
        msg = _tool_msg(_img(), additional_kwargs={"compacted": True})

        lane, vision = _patch_lane(can_see=False)
        with lane, vision:
            out = present(await describe_tool_media(msg, CONFIG))

        assert out.additional_kwargs["compacted"] is True
        assert MEDIA_DESCRIPTIONS_KEY in out.additional_kwargs

    async def test_the_prompt_carries_the_tool_name_and_the_result_text(self):
        """Without the surrounding text the vision model has no idea what it is looking at or why."""
        lane = patch(f"{_MOD}.model_can_view_images", AsyncMock(return_value=False))
        vision = patch(f"{_MOD}.describe_image", AsyncMock(return_value="ok"))
        with lane, vision as mock_vision:
            msg = _tool_msg({"type": "text", "text": "Image file /workspace/shot.png"}, _img())
            await describe_tool_media(msg, CONFIG)

        prompt = mock_vision.call_args.kwargs["prompt"]
        assert "read" in prompt
        assert "/workspace/shot.png" in prompt

    async def test_the_description_is_billed_to_the_runs_user(self):
        """Regression: no user_id reached the vision call, so its spend was booked to nobody."""
        lane, vision = _patch_lane(can_see=False)
        with lane, vision as mock_vision:
            await describe_tool_media(_tool_msg(_img()), CONFIG)

        assert mock_vision.call_args.kwargs["user_id"] == "user-1"


@pytest.mark.asyncio
class TestFailurePaths:
    async def test_a_failed_vision_call_degrades_instead_of_failing_the_tool(self):
        """describe_image returns None on a provider error; the tool result must still come back."""
        lane, vision = _patch_lane(can_see=False, description=None)
        with lane, vision:
            out = await describe_tool_media(_tool_msg(_img()), CONFIG)

        assert present(out).additional_kwargs[MEDIA_DESCRIPTIONS_KEY] == [MEDIA_DESCRIBE_FAILED]

    async def test_a_partial_failure_keeps_the_descriptions_that_did_succeed(self):
        lane = patch(f"{_MOD}.model_can_view_images", AsyncMock(return_value=False))
        vision = patch(f"{_MOD}.describe_image", AsyncMock(side_effect=["good", None]))
        with lane, vision:
            out = await describe_tool_media(_tool_msg(_img("A"), _img("B")), CONFIG)

        assert present(out).additional_kwargs[MEDIA_DESCRIPTIONS_KEY] == [
            "good",
            MEDIA_DESCRIBE_FAILED,
        ]

    async def test_no_vision_provider_says_so_instead_of_a_generic_failure(self):
        lane = patch(f"{_MOD}.model_can_view_images", AsyncMock(return_value=False))
        vision = patch(
            f"{_MOD}.describe_image",
            AsyncMock(
                side_effect=LLMNotConfiguredError("No configured AI provider can serve vision")
            ),
        )
        with lane, vision:
            async with captured_wide_event() as event:
                out = await describe_tool_media(_tool_msg(_img("A"), _img("B")), CONFIG)

        assert (
            present(out).additional_kwargs[MEDIA_DESCRIPTIONS_KEY]
            == [MEDIA_VISION_NOT_CONFIGURED] * 2
        )
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.TOOL} No vision provider for tool media",
                "error": "No configured AI provider can serve vision",
            }
        ]


@pytest.mark.asyncio
class TestMediaDescriptionMiddleware:
    async def test_it_describes_the_tool_result_it_wraps(self):
        described = _tool_msg(_img(), additional_kwargs={MEDIA_DESCRIPTIONS_KEY: ["prose"]})

        with patch(
            "app.agents.middleware.media.describe_tool_media",
            AsyncMock(return_value=described),
        ):
            result = await MediaDescriptionMiddleware().awrap_tool_call(
                _request(), AsyncMock(return_value=_tool_msg(_img()))
            )

        assert result.additional_kwargs[MEDIA_DESCRIPTIONS_KEY] == ["prose"]

    async def test_the_original_result_is_returned_when_there_is_nothing_to_do(self):
        original = _tool_msg()

        with patch("app.agents.middleware.media.describe_tool_media", AsyncMock(return_value=None)):
            result = await MediaDescriptionMiddleware().awrap_tool_call(
                _request(), AsyncMock(return_value=original)
            )

        assert result is original

    async def test_a_non_tool_message_result_passes_straight_through(self):
        """A tool returning a Command (handoff, HIL interrupt) must not be touched."""
        command = object()

        with patch("app.agents.middleware.media.describe_tool_media", AsyncMock()) as mock:
            result = await MediaDescriptionMiddleware().awrap_tool_call(
                _request(), AsyncMock(return_value=command)
            )

        assert result is command
        mock.assert_not_called()


class _Runtime:
    config = CONFIG


def _request() -> MagicMock:
    return MagicMock(spec=ToolCallRequest, runtime=_Runtime())
