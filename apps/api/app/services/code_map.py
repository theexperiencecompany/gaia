"""Asking the code map how GAIA works: its own released source, read by a service apart from the API.

The service (infra/docker/code-map) is optional: an instance with no CODE_MAP_URL has no such tool.
"""

import httpx
from pydantic import BaseModel, ConfigDict

from app.config.settings import settings
from app.constants.code_map import CODE_MAP_MAX_CHARS, CODE_MAP_TIMEOUT_SECONDS


class CodeExplored(BaseModel):
    """What the map found, and the release it read."""

    model_config = ConfigDict(extra="ignore")

    release: str
    text: str


class CodeMapUnavailableError(Exception):
    """The code map could not answer; the message is fit for the model."""


async def explore_code(query: str) -> CodeExplored:
    """Return the released code that answers query, cut to what one tool answer may hold."""
    if settings.CODE_MAP_URL is None:
        raise CodeMapUnavailableError("GAIA's code cannot be read on this server.")
    try:
        async with httpx.AsyncClient(timeout=CODE_MAP_TIMEOUT_SECONDS) as client:
            response = await client.post(
                f"{settings.CODE_MAP_URL.rstrip('/')}/explore", json={"query": query}
            )
            response.raise_for_status()
    except httpx.HTTPError as error:
        raise CodeMapUnavailableError(
            "GAIA's code could not be read just now. Answer from the timeline, and say what you could not check."
        ) from error
    found = CodeExplored.model_validate(response.json())
    if len(found.text) > CODE_MAP_MAX_CHARS:
        cut = f"{found.text[:CODE_MAP_MAX_CHARS]}\n(cut: name fewer functions to see the rest)"
        return found.model_copy(update={"text": cut})
    return found
