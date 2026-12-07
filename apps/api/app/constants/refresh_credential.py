"""Constants for the rotating refresh credential shared by devices and connected-app grants."""

from typing import Final

REFRESH_TOKEN_BYTES: Final[int] = 32
REFRESH_TOKEN_RETRY_GRACE_SECONDS: Final[int] = 60
REFRESH_RETRY_PREFIX: Final[str] = "refreshretry:"
