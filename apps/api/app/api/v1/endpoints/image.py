"""
Router module for image generation and image-to-text endpoints.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import StreamingResponse

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.decorators import tiered_rate_limit
from app.models.image_models import ImageToTextResponse
from app.models.message_models import MessageRequest
from app.models.user_models import AuthenticatedUser
from app.services.analytics_service import capture
from app.services.image_service import (
    api_generate_image,
    generate_image_stream,
    image_to_text_endpoint,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.chat import ImageDescribed, ImageGenerated
from shared.py.conversation_wire import ImageData
from shared.py.wide_events import log

router = APIRouter()


@router.post("/image/generate")
@tiered_rate_limit("generate_image")
async def image(
    request: MessageRequest, user: Annotated[AuthenticatedUser, Depends(get_current_user)]
) -> ImageData:
    """Generate an image based on the text prompt."""
    log.set(operation="generate", prompt_length=len(request.message))
    response = await api_generate_image(request.message, user.user_id)
    log.set(outcome="success")
    capture(UserId(user.user_id), ImageGenerated())
    return response


@router.post("/image/text")
@tiered_rate_limit("file_analysis")
async def image_to_text(
    message: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ImageToTextResponse:
    """Extract text from an image using OCR."""
    log.set(
        operation="image_to_text",
        file_name=file.filename,
        mime_type=file.content_type,
        prompt_length=len(message),
    )
    response = await image_to_text_endpoint(message, file, user.user_id)
    log.set(outcome="success")
    capture(UserId(user.user_id), ImageDescribed())
    return response


@router.post("/image/generate/stream", response_class=StreamingResponse)
@tiered_rate_limit("generate_image")
async def image_stream(
    request: MessageRequest, user: Annotated[AuthenticatedUser, Depends(get_current_user)]
) -> StreamingResponse:
    """Generate an image with streaming response."""
    log.set(
        operation="generate_stream",
        prompt_length=len(request.message),
        outcome="success",
    )
    return StreamingResponse(
        generate_image_stream(request.message, user.user_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
