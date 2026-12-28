"""The web origins this deployment trusts, for CORS and for form posts that act without a session."""

import re

from app.config.deployment import OriginPolicy
from app.config.settings import settings


def get_allowed_origins() -> list[str]:
    """Return the exact origins CORS allows under the deployment's origin policy."""
    allowed_origins = [settings.FRONTEND_URL]
    policy = settings.deployment.trusted_origins
    if policy is OriginPolicy.INSTANCE:
        return allowed_origins

    # Desktop app embedded Next.js server ports (5174 is preferred; 5175-5180
    # are fallbacks when the preferred port is already in use)
    desktop_origins = [f"http://localhost:{port}" for port in range(5174, 5181)]

    if policy is OriginPolicy.GAIA_CLOUD:
        # Only allow trusted HTTPS origins in production
        allowed_origins.extend(
            [
                "https://heygaia.io",
                "https://www.heygaia.io",
                "https://heygaia.app",
                *desktop_origins,
            ]
        )
    else:
        # Allow development origins
        allowed_origins.extend(
            [
                "http://localhost:3000",
                *desktop_origins,
            ]
        )

    return allowed_origins


def get_allowed_origin_regex() -> str | None:
    """Regex of additional allowed origins (local development only).

    Matches any localhost origin on any port over http or https, with or
    without a subdomain — covers dev servers on arbitrary ports (e.g. worktree
    ports) and *.localhost tunnels alike.
    """
    if settings.deployment.trusted_origins is not OriginPolicy.LOCAL_DEVELOPMENT:
        return None
    return r"^https?://([a-z0-9-]+\.)?localhost(?::\d+)?$"


def is_allowed_origin(origin: str | None) -> bool:
    """Whether a request's Origin header names one of this deployment's own pages."""
    if origin is None:
        return False
    if origin in {allowed.rstrip("/") for allowed in get_allowed_origins()}:
        return True
    pattern = get_allowed_origin_regex()
    return pattern is not None and re.fullmatch(pattern, origin) is not None
