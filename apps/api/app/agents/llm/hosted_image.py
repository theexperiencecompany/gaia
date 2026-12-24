"""GAIA Cloud's own image generator, a Cloudflare Worker that reports neither usage nor a price."""

import httpx

from app.constants.llm import (
    HOSTED_IMAGE_GENERATION_URL,
    HOSTED_IMAGE_MODEL_NAME,
    IMAGE_GENERATION_LABEL,
    IMAGE_GENERATION_TIMEOUT_SECONDS,
)
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner, recorded_call

http_async_client = httpx.AsyncClient(timeout=IMAGE_GENERATION_TIMEOUT_SECONDS)


async def draw_hosted_image(prompt: str, *, user_id: str) -> bytes:
    """Draw prompt on the hosted generator; its row is unpriced, since nothing says what an image costs."""
    async with recorded_call(
        HOSTED_IMAGE_MODEL_NAME,
        CallSubject(IMAGE_GENERATION_LABEL),
        owner=CallOwner(user_id=user_id),
    ) as answer:
        response = await http_async_client.post(
            HOSTED_IMAGE_GENERATION_URL, json={"imageprompt": prompt}
        )
        response.raise_for_status()
        answer.reports_nothing = True
    return response.content
