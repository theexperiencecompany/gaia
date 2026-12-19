"""Constants for the rotating refresh credential shared by devices and connected-app grants."""

from typing import Final

REFRESH_TOKEN_BYTES: Final[int] = 32  # 256-bit opaque refresh token
# A retry of the just-consumed token within this window gets the same replacement; a replay after it revokes.
REFRESH_TOKEN_RETRY_GRACE_SECONDS: Final[int] = 60
