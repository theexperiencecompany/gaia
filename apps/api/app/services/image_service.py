from collections.abc import AsyncGenerator
from datetime import UTC, datetime
import json
import re
import uuid

from fastapi import HTTPException, UploadFile

from app.agents.llm.exceptions import LLMNotConfiguredError
from app.agents.prompts.image_prompts import IMAGE_PROMPT_REFINER
from app.constants.files import CLOUDINARY_IMAGE, BlobKind
from app.constants.media import PNG_MIME
from app.db.repositories.files import file_repository
from app.models.files_models import FileDocument
from app.models.image_models import ImageToTextResponse
from app.services.blob_store import blob_store
from app.services.conversation.chat_utils import do_prompt_no_stream
from app.services.image_utils import (
    ImageGenerationNotConfiguredError,
    convert_image_to_text,
    generate_image,
)
from shared.py.conversation_wire import ImageData
from shared.py.wide_events import get_trace_id, log, log_context


def generate_public_id(refined_text: str, max_length: int = 50) -> str:
    slug = re.sub(r"\s+", "-", refined_text.lower())
    slug = re.sub(r"[^a-z0-9\-]", "", slug)
    slug = slug[:max_length]
    unique_suffix = uuid.uuid4().hex[:8]
    return f"generated_image_{slug}_{unique_suffix}"


async def _store_image(png: bytes, prompt: str, user_id: str, conversation_id: str | None) -> str:
    """Store a generated image and the row that names it, which is how it is ever deleted; return its URL."""
    public_id = generate_public_id(prompt)
    store = blob_store()
    url = await store.put(
        user_id,
        public_id,
        png,
        resource_type=CLOUDINARY_IMAGE,
        kind=BlobKind.GENERATED_IMAGE,
        content_type=PNG_MIME,
    )
    try:
        await file_repository.create(
            FileDocument(
                file_id=str(uuid.uuid4()),
                kind=BlobKind.GENERATED_IMAGE,
                filename=f"{public_id}.png",
                type=PNG_MIME,
                size=len(png),
                url=url,
                public_id=public_id,
                user_id=user_id,
                conversation_id=conversation_id,
                created_at=datetime.now(UTC),
            )
        )
    except Exception:
        # Its chat may be gone by now, and then nothing would ever name the image.
        await store.delete(user_id, public_id, resource_type=CLOUDINARY_IMAGE)
        raise
    return url


async def api_generate_image(
    message: str,
    user_id: str,
    improve_prompt: bool = True,
    conversation_id: str | None = None,
) -> ImageData:
    """Generate an image from the prompt and store it under the user, as a file of the chat when one is named."""
    log.set(
        component="image_service",
        operation="generate_image",
        improve_prompt=improve_prompt,
    )
    try:
        original_message = message

        if improve_prompt:
            improved_prompt = await do_prompt_no_stream(
                prompt=IMAGE_PROMPT_REFINER.format(message=message), user_id=user_id
            )
            refined_text = ", ".join(
                part.strip()
                for part in [
                    message or "",
                    improved_prompt.response or "",
                ]
                if part.strip()
            )

            if not refined_text:
                log.error("Failed to generate an improved prompt.")
                raise ValueError(
                    "Failed to generate an improved prompt or fallback to the original prompt."
                )

            message = refined_text

        image_bytes = await generate_image(message, user_id=user_id)

        # Both image generators return PNG (output_format png, gpt-image-2's default).
        image_url = await _store_image(image_bytes, message, user_id, conversation_id)
        log.info("Image uploaded successfully. URL", image_url=image_url)

        return ImageData(
            url=image_url,
            prompt=original_message,
            improved_prompt=(message if improve_prompt and original_message != message else None),
        )

    except ImageGenerationNotConfiguredError as e:
        log.warning("Image generation is not configured on this instance")
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        log.error(
            "Error occurred while processing image generation",
            error=str(e),
            error_type=type(e).__name__,
        )
        # No explicit detail: Starlette fills it from the status phrase, which
        # for 500 is the exact same "Internal Server Error" string.
        raise HTTPException(status_code=500) from e


async def image_to_text_endpoint(
    message: str, file: UploadFile, user_id: str
) -> ImageToTextResponse:
    """Describe an uploaded image, answering message about it; the vision call is billed to user_id."""
    log.set(component="image_service", operation="image_to_text")
    try:
        response = await convert_image_to_text(file, message, user_id)
        log.set(outcome="success")
        return ImageToTextResponse(response=response)

    except HTTPException:
        # An unreadable upload is the caller's problem, not a 500 — let the
        # status the conversion chose reach them.
        raise
    except LLMNotConfiguredError as e:
        log.warning("No vision provider configured for image-to-text")
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        log.error(
            "Error occurred while processing image-to-text",
            error=str(e),
            error_type=type(e).__name__,
        )
        # No explicit detail: Starlette fills it from the status phrase, which
        # for 500 is the exact same "Internal Server Error" string.
        raise HTTPException(status_code=500) from e


async def generate_image_stream(query_text: str, user_id: str) -> AsyncGenerator[str, None]:
    """Stream image generation as SSE lines.

    Runs after the request's http_request event has emitted, so it needs its
    own log boundary or the outcome is silently discarded. Still inherits the
    request's trace_id via get_trace_id().
    """
    async with log_context(
        "image_generation_stream",
        trace_id=get_trace_id() or None,
        prompt_length=len(query_text),
    ):
        try:
            yield f"data: {json.dumps({'status': 'generating_image'})}\n\n"

            # Get image result with the new structure
            image_result = await api_generate_image(query_text, user_id)

            # Format the response to match the expected frontend format
            yield f"data: {json.dumps({'image_data': image_result.model_dump()})}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            log.error("Error generating image", error=str(e), error_type=type(e).__name__)
            yield f"data: {json.dumps({'error': f'Failed to generate image: {e!s}'})}\n\n"
            yield "data: [DONE]\n\n"
