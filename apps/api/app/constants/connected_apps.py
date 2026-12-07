"""Constants for connected apps: outside AI apps a user lets act on their GAIA over MCP."""

from datetime import timedelta
from typing import Final

CONNECTED_APP_REFRESH_RETRY_PREFIX: Final[str] = "connectedapp:refreshretry:"
CONNECTED_APP_GRANT_IDLE_EXPIRY: Final[timedelta] = timedelta(days=90)
