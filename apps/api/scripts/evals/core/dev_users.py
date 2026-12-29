"""Minting and impersonating the throwaway users the live-chat harnesses run as.

Four scripts each carried their own _provision, and all four did the same
three things in the same order: mint a dev user, grant it Pro (the API is
paid-only, so a turn from a free user is a 402 before it ever reaches the agent),
then write an onboarding profile through the real PATCH so the product's own
prewarm fills the cache the agent reads back.

The order matters and is the reason this is one function rather than three:
granting Pro before the user exists is a no-op, and PATCHing preferences before
the grant races the paywall. Getting that wrong shows up as a report full of
402s, which reads like a model regression.
"""

from __future__ import annotations

import asyncio

import httpx

from app.models.user_models import OnboardingPreferences

#: The display name a minted dev user gets when a script does not care.
DEFAULT_NAME = "Alex"


def dev_client(email: str) -> httpx.AsyncClient:
    """Build a client authenticated as email on the dev bypass.

    Both the header and the cookie are sent because the bypass is read from
    either depending on the route: REST endpoints take X-Dev-User, and the
    chat stream reads the cookie. Sending one and not the other authenticates
    for part of a run and 401s for the rest.
    """
    return httpx.AsyncClient(
        headers={"X-Dev-User": email},
        cookies={"dev_bypass_user": email},
    )


def _raise_refused(step: str, response: httpx.Response) -> None:
    if response.is_error:
        raise RuntimeError(f"{step} refused: HTTP {response.status_code}: {response.text[:200]}")


async def _post_with_429_retry(
    client: httpx.AsyncClient, url: str, *, json: dict[str, object], max_retries: int = 4
) -> httpx.Response:
    """Retry local dev requests that hit the per-minute anonymous IP rate limit."""
    for attempt in range(max_retries):
        response = await client.post(url, json=json)
        if response.status_code != 429:
            return response
        raw_after = response.headers.get("retry-after", "")
        try:
            delay = max(1.0, min(65.0, float(raw_after)))
        except ValueError:
            delay = float(min(30, 5 * (attempt + 1)))
        await asyncio.sleep(delay)
    return await client.post(url, json=json)


async def mint(
    client: httpx.AsyncClient, api_url: str, email: str, name: str = DEFAULT_NAME
) -> None:
    """Create the dev user. Idempotent on the API side, so a re-run is safe."""
    _raise_refused(
        "dev user mint",
        await _post_with_429_retry(
            client, f"{api_url}/api/v1/dev/users", json={"email": email, "name": name}
        ),
    )


async def grant_pro(client: httpx.AsyncClient, api_url: str, email: str) -> None:
    """Give the dev user a subscription through the API under test, whose database holds the user."""
    _raise_refused(
        "dev Pro grant",
        await _post_with_429_retry(
            client, f"{api_url}/api/v1/dev/seed", json={"email": email, "pro": True}
        ),
    )


async def set_preferences(
    client: httpx.AsyncClient, api_url: str, email: str, preferences: OnboardingPreferences
) -> None:
    """Write onboarding answers through the product's own PATCH."""
    await client.patch(
        f"{api_url}/api/v1/onboarding/preferences",
        headers={"X-Dev-User": email},
        json=preferences.model_dump(mode="json", exclude_none=True),
    )


async def provision(
    api_url: str,
    email: str,
    preferences: OnboardingPreferences | None = None,
    *,
    name: str = DEFAULT_NAME,
) -> None:
    """Provision a fresh Pro dev user, optionally carrying an onboarding profile.

    preferences is optional only so a caller that genuinely wants the
    default-onboarding state can say so explicitly; every current caller passes
    one, because what the agent says to a new user is mostly a function of it.
    """
    async with httpx.AsyncClient(timeout=60.0) as client:
        await mint(client, api_url, email, name)
        await grant_pro(client, api_url, email)
        if preferences is not None:
            await set_preferences(client, api_url, email, preferences)
