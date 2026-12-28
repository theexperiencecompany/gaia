"""Unit tests for image service operations."""

from collections.abc import Iterator
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException, UploadFile
import pytest

from app.agents.llm.exceptions import LLMNotConfiguredError
from app.config.settings import settings
from app.constants.files import BlobKind
from app.services.blob_store import LocalBlobMeta
from app.services.conversation.chat_utils import PromptResponse
from app.services.image_service import (
    api_generate_image,
    generate_image_stream,
    generate_public_id,
    image_to_text_endpoint,
)
from app.services.image_utils import (
    IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE,
    ImageGenerationNotConfiguredError,
)
from shared.py.conversation_wire import ImageData
from tests.helpers import captured_wide_event, last_await


@pytest.fixture(autouse=True)
def file_rows() -> Iterator[AsyncMock]:
    """Stand in for the files table; yields the insert of an image's row."""
    with patch("app.services.image_service.file_repository.create", AsyncMock()) as create:
        yield create


# ---------------------------------------------------------------------------
# generate_public_id
# ---------------------------------------------------------------------------


class TestGeneratePublicId:
    def test_basic_slug_generation(self):
        result = generate_public_id("A beautiful sunset")
        assert result.startswith("generated_image_a-beautiful-sunset_")
        assert len(result.split("_")[-1]) == 8  # uuid hex suffix

    def test_removes_special_characters(self):
        result = generate_public_id("Hello! @World #2024")
        # After slugification: "hello-world-2024" (special chars removed)
        assert "!" not in result
        assert "@" not in result
        assert "#" not in result

    def test_truncates_long_slugs(self):
        long_text = "a" * 100
        result = generate_public_id(long_text, max_length=50)
        # slug portion should be limited
        prefix = "generated_image_"
        slug_and_suffix = result[len(prefix) :]
        slug = slug_and_suffix.rsplit("_", 1)[0]
        assert len(slug) <= 50

    def test_handles_empty_string(self):
        result = generate_public_id("")
        assert result.startswith("generated_image_")

    def test_handles_whitespace_only(self):
        result = generate_public_id("   ")
        assert result.startswith("generated_image_")

    def test_unique_ids_each_call(self):
        id1 = generate_public_id("same text")
        id2 = generate_public_id("same text")
        assert id1 != id2

    def test_lowercases_text(self):
        result = generate_public_id("UPPERCASE")
        assert "uppercase" in result
        assert "UPPERCASE" not in result


# ---------------------------------------------------------------------------
# api_generate_image
# ---------------------------------------------------------------------------


class TestApiGenerateImage:
    async def test_generates_image_with_improved_prompt(self):
        with (
            patch(
                "app.services.image_service.do_prompt_no_stream",
                new_callable=AsyncMock,
                return_value=PromptResponse(response="enhanced artistic sunset"),
            ) as refine,
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=b"fake_image_bytes",
            ) as generate,
            patch(
                "app.services.blob_store.cloudinary.uploader.upload",
                return_value={"secure_url": "https://cdn.example.com/image.png"},
            ),
        ):
            result = await api_generate_image("sunset", "user-1")

        assert "sunset" in refine.call_args.kwargs["prompt"]
        assert refine.call_args.kwargs["user_id"] == "user-1"
        assert result.url == "https://cdn.example.com/image.png"
        assert result.prompt == "sunset"
        assert result.improved_prompt is not None
        generate.assert_awaited_once_with(result.improved_prompt, user_id="user-1")

    async def test_an_unconfigured_generator_is_a_503_naming_the_fix(self):
        with patch(
            "app.services.image_service.generate_image",
            new_callable=AsyncMock,
            side_effect=ImageGenerationNotConfiguredError("Add an OpenAI key in Settings."),
        ):
            async with captured_wide_event() as event:
                with pytest.raises(HTTPException) as raised:
                    await api_generate_image("a cat", "user-1", improve_prompt=False)

        assert (raised.value.status_code, raised.value.detail) == (
            503,
            "Add an OpenAI key in Settings.",
        )
        assert event["warnings"] == [
            {
                "msg": "Image generation is not configured on this instance",
                "error_type": "ImageGenerationNotConfiguredError",
                "error": "Add an OpenAI key in Settings.",
            }
        ]

    async def test_a_self_hosted_image_is_stored_as_a_generated_image(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "LOCAL_FILE_STORAGE_PATH", str(tmp_path))
        monkeypatch.setattr("app.services.blob_store._is_mountpoint", lambda _p: True)
        with patch(
            "app.services.image_service.generate_image",
            new_callable=AsyncMock,
            return_value=b"png",
        ):
            result = await api_generate_image("a cat", "user-1", improve_prompt=False)

        key = result.url.rsplit("/", 1)[-1]
        meta = (tmp_path / "user-1" / key / "meta.json").read_text()
        assert LocalBlobMeta.model_validate_json(meta).kind is BlobKind.GENERATED_IMAGE

    async def test_an_image_that_cannot_be_recorded_is_not_left_stored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "LOCAL_FILE_STORAGE_PATH", str(tmp_path))
        monkeypatch.setattr("app.services.blob_store._is_mountpoint", lambda _p: True)
        with (
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=b"png",
            ),
            patch(
                "app.services.image_service.file_repository.create",
                new_callable=AsyncMock,
                side_effect=OSError("the chat is gone"),
            ),
            pytest.raises(HTTPException),
        ):
            await api_generate_image("a cat", "user-1", improve_prompt=False)

        assert list(tmp_path.glob("user-1/*")) == []

    async def test_generates_image_without_prompt_improvement(self):
        with (
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=b"fake_bytes",
            ),
            patch(
                "app.services.blob_store.cloudinary.uploader.upload",
                return_value={"secure_url": "https://cdn.example.com/img.png"},
            ),
        ):
            result = await api_generate_image("a cat", "user-1", improve_prompt=False)

        assert result.url == "https://cdn.example.com/img.png"
        assert result.prompt == "a cat"
        assert result.improved_prompt is None

    async def test_raises_500_on_invalid_dict_return(self):
        with (
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value={"no_image_key": "data"},
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await api_generate_image("test", "user-1", improve_prompt=False)

            assert exc_info.value.status_code == 500

    async def test_raises_500_on_unexpected_type(self):
        with (
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=12345,
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await api_generate_image("test", "user-1", improve_prompt=False)

            assert exc_info.value.status_code == 500

    async def test_raises_500_on_generation_error(self):
        with (
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                side_effect=Exception("GPU error"),
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await api_generate_image("test", "user-1", improve_prompt=False)

            assert exc_info.value.status_code == 500
            # The body reaches the client; pin it, not just the status.
            assert exc_info.value.detail == "Internal Server Error"
            assert isinstance(exc_info.value.__cause__, Exception)

    async def test_raises_when_improved_prompt_is_empty(self):
        """When both message and improved prompt resolve to empty, should raise."""
        with (
            patch(
                "app.services.image_service.do_prompt_no_stream",
                new_callable=AsyncMock,
                return_value=PromptResponse(response=""),
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await api_generate_image("", "user-1", improve_prompt=True)

            assert exc_info.value.status_code == 500

    async def test_improved_prompt_is_none_when_unchanged(self):
        """When the refined text equals the original, improved_prompt should be None."""
        with (
            patch(
                "app.services.image_service.do_prompt_no_stream",
                new_callable=AsyncMock,
                return_value=PromptResponse(response=""),
            ),
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=b"bytes",
            ),
            patch(
                "app.services.blob_store.cloudinary.uploader.upload",
                return_value={"secure_url": "https://cdn.example.com/same.png"},
            ),
        ):
            # message is "hello" and response is empty, so refined = "hello"
            # which equals original, so improved_prompt should be None
            result = await api_generate_image("hello", "user-1", improve_prompt=True)

        assert result.improved_prompt is None


# ---------------------------------------------------------------------------
# image_to_text_endpoint
# ---------------------------------------------------------------------------


class TestImageToTextEndpoint:
    async def test_converts_image_to_text(self):
        mock_file = MagicMock(spec=UploadFile)
        mock_file.filename = "test.png"

        with patch(
            "app.services.image_service.convert_image_to_text",
            new_callable=AsyncMock,
            return_value="A photo of a cat",
        ) as convert:
            result = await image_to_text_endpoint("Describe this image", mock_file, "user-1")

        assert result.response == "A photo of a cat"
        # The vision call is billed to whoever uploaded the image.
        assert last_await(convert).args == (mock_file, "Describe this image", "user-1")

    async def test_no_vision_provider_is_a_503_naming_the_fix(self):
        with patch(
            "app.services.image_service.convert_image_to_text",
            new_callable=AsyncMock,
            side_effect=LLMNotConfiguredError("Add a vision-capable model."),
        ):
            async with captured_wide_event() as event:
                with pytest.raises(HTTPException) as raised:
                    await image_to_text_endpoint("Describe", MagicMock(spec=UploadFile), "user-1")

        assert (raised.value.status_code, raised.value.detail) == (
            503,
            "Add a vision-capable model.",
        )
        assert event["warnings"] == [
            {
                "msg": "No vision provider configured for image-to-text",
                "error_type": "LLMNotConfiguredError",
                "error": "Add a vision-capable model.",
            }
        ]

    async def test_raises_500_on_conversion_error(self):
        mock_file = MagicMock(spec=UploadFile)

        with patch(
            "app.services.image_service.convert_image_to_text",
            new_callable=AsyncMock,
            side_effect=Exception("OCR failed"),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await image_to_text_endpoint("Describe", mock_file, "user-1")

            assert exc_info.value.status_code == 500


# ---------------------------------------------------------------------------
# generate_image_stream
# ---------------------------------------------------------------------------


class TestGenerateImageStream:
    async def test_yields_generating_status_and_image_data(self):
        image_result = ImageData(
            url="https://cdn.example.com/img.png",
            prompt="sunset",
            improved_prompt="golden sunset",
        )
        with patch(
            "app.services.image_service.api_generate_image",
            new_callable=AsyncMock,
            return_value=image_result,
        ) as generate:
            chunks = []
            async for chunk in generate_image_stream("sunset", "user-1"):
                chunks.append(chunk)

        generate.assert_awaited_once_with("sunset", "user-1")
        assert len(chunks) == 3
        # First chunk: generating status
        first_data = json.loads(chunks[0].replace("data: ", "").strip())
        assert first_data["status"] == "generating_image"
        # Second chunk: image data
        second_data = json.loads(chunks[1].replace("data: ", "").strip())
        assert second_data["image_data"] == {
            "url": "https://cdn.example.com/img.png",
            "prompt": "sunset",
            "improved_prompt": "golden sunset",
        }
        # Third chunk: DONE
        assert "[DONE]" in chunks[2]

    async def test_yields_error_on_failure(self):
        with patch(
            "app.services.image_service.api_generate_image",
            new_callable=AsyncMock,
            side_effect=Exception("generation failed"),
        ):
            chunks = []
            async for chunk in generate_image_stream("fail", "user-1"):
                chunks.append(chunk)

        assert len(chunks) == 3
        # First chunk: generating status
        first_data = json.loads(chunks[0].replace("data: ", "").strip())
        assert first_data["status"] == "generating_image"
        # Second chunk: error
        error_data = json.loads(chunks[1].replace("data: ", "").strip())
        assert "error" in error_data
        assert "generation failed" in error_data["error"]
        # Third chunk: DONE
        assert "[DONE]" in chunks[2]


class TestTheImagesRow:
    """An image is deleted by the row that names it, so none is kept without one."""

    async def test_the_image_is_a_file_of_the_chat_it_was_made_in(
        self, file_rows: AsyncMock
    ) -> None:
        with (
            patch("app.services.image_service.generate_image", AsyncMock(return_value=b"png!")),
            patch(
                "app.services.blob_store.cloudinary.uploader.upload",
                return_value={"secure_url": "https://cdn.example.com/cat.png"},
            ) as upload,
        ):
            await api_generate_image(
                "a cat", "user-1", improve_prompt=False, conversation_id="conv-1"
            )

        [row] = last_await(file_rows).args
        public_id = upload.call_args.kwargs["public_id"]
        assert (row.kind, row.url, row.public_id, row.filename, row.type, row.size) == (
            BlobKind.GENERATED_IMAGE,
            "https://cdn.example.com/cat.png",
            public_id,
            f"{public_id}.png",
            "image/png",
            4,
        )
        assert (row.user_id, row.conversation_id) == ("user-1", "conv-1")

    async def test_an_image_whose_row_cannot_be_written_is_deleted_again(
        self, file_rows: AsyncMock
    ) -> None:
        file_rows.side_effect = RuntimeError("its chat was deleted meanwhile")
        with (
            patch("app.services.image_service.generate_image", AsyncMock(return_value=b"png!")),
            patch("app.services.blob_store.cloudinary.uploader") as cloud,
        ):
            cloud.upload.return_value = {"secure_url": "https://cdn.example.com/cat.png"}
            cloud.destroy.return_value = {"result": "ok"}
            with pytest.raises(HTTPException):
                await api_generate_image("a cat", "user-1", improve_prompt=False)

        cloud.destroy.assert_called_once_with(
            cloud.upload.call_args.kwargs["public_id"], resource_type="image", invalidate=True
        )


class TestApiGenerateImagePins:
    async def test_log_context_and_upload_kwargs_are_exact(self):
        with (
            patch("app.services.image_service.log") as log,
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=b"img",
            ),
            patch(
                "app.services.blob_store.cloudinary.uploader.upload",
                return_value={"secure_url": "https://cdn.example.com/img.png"},
            ) as upload,
        ):
            await api_generate_image("a cat", "user-1", improve_prompt=False)

        log.set.assert_called_once_with(
            component="image_service", operation="generate_image", improve_prompt=False
        )
        kwargs = upload.call_args.kwargs  # uploader.upload is synchronous
        assert kwargs["resource_type"] == "image"
        assert kwargs["overwrite"] is True
        # generate_public_id embeds a random suffix; pin only its stable part.
        assert kwargs["public_id"].startswith("generated_image_a-cat_")
        log.info.assert_called_once_with(
            "Image uploaded successfully. URL", image_url="https://cdn.example.com/img.png"
        )

    async def test_an_unconfigured_generator_is_a_503_naming_the_fix(self):
        with (
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                side_effect=ImageGenerationNotConfiguredError(
                    IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE
                ),
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await api_generate_image("test", "user-1", improve_prompt=False)

        assert exc_info.value.status_code == 503
        assert exc_info.value.detail == IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE

    async def test_improved_prompt_carries_the_refined_text(self):
        with (
            patch(
                "app.services.image_service.do_prompt_no_stream",
                new_callable=AsyncMock,
                return_value=PromptResponse(response="a watercolor cat"),
            ),
            patch(
                "app.services.image_service.generate_image",
                new_callable=AsyncMock,
                return_value=b"img",
            ),
            patch(
                "app.services.blob_store.cloudinary.uploader.upload",
                return_value={"secure_url": "https://cdn.example.com/img.png"},
            ),
        ):
            result = await api_generate_image("a cat", "user-1", improve_prompt=True)

        # refined text is "<original>, <improvement>" — both parts stripped+joined
        assert result.improved_prompt == "a cat, a watercolor cat"
        assert result.prompt == "a cat"


class TestImageToTextEndpointPins:
    async def test_success_response_and_log_are_exact(self):
        upload = MagicMock(spec=UploadFile)
        with (
            patch("app.services.image_service.log") as log,
            patch(
                "app.services.image_service.convert_image_to_text",
                new_callable=AsyncMock,
                return_value="a red bicycle",
            ) as convert,
        ):
            response = await image_to_text_endpoint("what is this?", upload, "user-1")

        assert response.response == "a red bicycle"
        convert.assert_awaited_once_with(upload, "what is this?", "user-1")
        log.set.assert_any_call(component="image_service", operation="image_to_text")
        log.set.assert_any_call(outcome="success")

    async def test_http_exception_passes_through_unwrapped(self):
        upload = MagicMock(spec=UploadFile)
        original = HTTPException(status_code=415, detail="unsupported media")
        with patch(
            "app.services.image_service.convert_image_to_text",
            new_callable=AsyncMock,
            side_effect=original,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await image_to_text_endpoint("q", upload, "user-1")

        assert exc_info.value is original

    async def test_unexpected_error_raises_500_with_exact_log(self):
        upload = MagicMock(spec=UploadFile)
        with (
            patch("app.services.image_service.log") as log,
            patch(
                "app.services.image_service.convert_image_to_text",
                new_callable=AsyncMock,
                side_effect=RuntimeError("vision down"),
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await image_to_text_endpoint("q", upload, "user-1")

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Internal Server Error"
        assert isinstance(exc_info.value.__cause__, RuntimeError)
        log.error.assert_called_once_with(
            "Error occurred while processing image-to-text",
            error="vision down",
            error_type="RuntimeError",
        )
