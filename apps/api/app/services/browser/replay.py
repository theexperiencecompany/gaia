"""Short replay codes for a finished run's recap.

When a browser task finishes (success or failure), its step screenshots are already
uploaded. A short code maps to the frames they were served at, so the delivered
recap link ({FRONTEND_URL}/recap/{code}) opens the web app's recap page, which reads
the frames from GET /api/v1/browser/replays/{code}. The code is the secret, and the
images are whatever URLs the run produced, whether an object store or this API served them.
"""

from __future__ import annotations

from time import perf_counter

from app.config.settings import settings
from app.constants.browser import (
    BROWSER_LIVE_CODE_ENTROPY_BYTES,
    BROWSER_RECAP_PATH,
    BROWSER_REPLAY_CODE_KEY_PREFIX,
    BROWSER_REPLAY_CODE_TTL_SECONDS,
)
from app.constants.log_tags import LogTag
from app.schemas.browser import BrowserTaskFrame, ReplayRecord
from app.services.browser.capability_code import CapabilityCodes
from app.services.browser.exceptions import BrowserUnavailableError
from shared.py.wide_events import log

_CODES = CapabilityCodes(
    BROWSER_REPLAY_CODE_KEY_PREFIX, ReplayRecord, entropy_bytes=BROWSER_LIVE_CODE_ENTROPY_BYTES
)


async def resolve_replay_code(code: str) -> ReplayRecord | None:
    """Return the finished session a replay code opens, or None if unknown or expired."""
    return await _CODES.resolve(code)


async def create_replay_link(session_id: str, frames: list[BrowserTaskFrame]) -> str | None:
    """Return the web app's recap link, or None when there is nothing to replay or the code was not kept.

    Takes the frames the run really uploaded rather than a step count: an upload is
    best-effort, so a count would promise frames the recap cannot show.
    """
    if not frames:
        return None
    started = perf_counter()
    try:
        code = await _CODES.mint(
            ReplayRecord(session_id=session_id, frames=frames), ttl=BROWSER_REPLAY_CODE_TTL_SECONDS
        )
    except BrowserUnavailableError as exc:
        # The run's result still goes out, only without a recap link that would open nothing.
        log.error(f"{LogTag.BROWSER} Browser replay code not stored", error_type=type(exc).__name__)
        return None
    mint_ms = round((perf_counter() - started) * 1000)
    log.set_ns("browser", session_id=session_id, replay_shots=len(frames), replay_mint_ms=mint_ms)
    log.info(
        f"{LogTag.BROWSER} Browser replay code minted", shot_count=len(frames), mint_ms=mint_ms
    )
    return f"{settings.FRONTEND_URL}{BROWSER_RECAP_PATH.format(code=code)}"
