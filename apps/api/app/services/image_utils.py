import base64

from fastapi import HTTPException, UploadFile

from app.agents.llm.hosted_image import draw_hosted_image
from app.agents.llm.image_codec import ImageCodec, InvalidImageError
from app.agents.llm.openai_sdk import OpenAIAccess, create_image
from app.agents.llm.vision import describe_image
from app.agents.prompts.image_prompts import IMAGE_TO_TEXT_PROMPT
from app.config.settings import settings
from app.constants.media import MAX_IMAGE_FILE_BYTES
from app.constants.providers import CredentialProviderName
from app.services.providers.provider_credentials_service import ProviderConfig, resolve

IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE = (
    "Image generation is not configured. Add an OpenAI API key in Settings → AI Providers."
)


class ImageGenerationNotConfiguredError(RuntimeError):
    """No image generator can serve this instance: outside production, no OpenAI key."""


async def generate_image(imageprompt: str, *, user_id: str) -> bytes:
    """Generate an image: GAIA's hosted generator in production, the operator's OpenAI key elsewhere.

    Metered to user_id and never charged. Raises ImageGenerationNotConfiguredError
    without an OpenAI key outside production.
    """
    if settings.deployment.hosted_models:
        return await draw_hosted_image(imageprompt, user_id=user_id)
    config: ProviderConfig | None = await resolve(CredentialProviderName.OPENAI)
    if config is None or not config.api_key:
        raise ImageGenerationNotConfiguredError(IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE)
    encoded = await create_image(OpenAIAccess(config.api_key), imageprompt, user_id=user_id)
    if not encoded:
        raise ValueError("OpenAI image generation returned no image data")
    return base64.b64decode(encoded)


async def convert_image_to_text(image: UploadFile, message: str, user_id: str) -> str:
    """Answer message about an uploaded image.

    Runs on the same codec and vision model as the agent's read tool, so there
    is one way to turn an image into words rather than two that drift apart. The
    upload's declared content_type is ignored — the codec sniffs the real
    format from the bytes and transcodes anything a provider won't take.
    """
    data = await image.read(MAX_IMAGE_FILE_BYTES + 1)
    if len(data) > MAX_IMAGE_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds the upload limit.")
    try:
        inline = await ImageCodec.from_bytes(data)
    except InvalidImageError as exc:
        raise HTTPException(status_code=400, detail=f"Unreadable image: {exc}") from exc

    description = await describe_image(
        inline.base64,
        inline.mime_type,
        prompt=IMAGE_TO_TEXT_PROMPT.format(message=message),
        label="image_to_text",
        user_id=user_id,
    )
    if description is None:
        raise HTTPException(status_code=502, detail="The vision model is unavailable.")
    return description
