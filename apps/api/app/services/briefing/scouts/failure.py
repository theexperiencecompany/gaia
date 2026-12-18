"""What one failed scout read means for the user: signed out, not shared, broken, or the app is down.

The one place a failure becomes an app state. A replay keeps only a call's failure text, so the
text is what is read: an expired grant asks for a reconnect, an object the app will not share
with GAIA asks the user to share it, a call the app no longer knows (not found) or an answer whose
shape moved is our reading broken and relearned at once, and anything else (a timeout, a 5xx, a
rate limit, a network error) is the app being down that day.
"""

import re

from app.models.scout_models import AppState
from app.services.mcp.mcp_errors import MCP_SIGNED_OUT_ERRORS
from app.services.workflow.playbook.evaluator import PlaceholderError
from app.utils.errors import AppError

_SIGNED_OUT = re.compile(
    r"\b(401|403)\b|unauthori[sz]ed|forbidden|invalid[_ ](?:api[_ ])?(?:key|token|grant)"
    r"|token (?:has )?expired|re-?authenticate|reconnect",
    re.IGNORECASE,
)
_NOT_SHARED = re.compile(
    r"shared with (?:your|the) integration|not shared|share (?:it|the page|the database) with"
    r"|restricted_resource|does not have access to",
    re.IGNORECASE,
)
_NOT_FOUND = re.compile(
    r"\b404\b|not[_ ]found|no such tool|unknown tool|does not exist|tool .* is not available",
    re.IGNORECASE,
)


def failure_state(error: Exception) -> AppState:
    """Return the app state a failed read puts its app in."""
    if isinstance(error, MCP_SIGNED_OUT_ERRORS):
        return AppState.SIGNED_OUT
    why = error.why if isinstance(error, AppError) else ""
    text = f"{error} {why}"
    if _NOT_SHARED.search(text):
        return AppState.NOT_SHARED
    if _SIGNED_OUT.search(text):
        return AppState.SIGNED_OUT
    if isinstance(error, PlaceholderError) or _NOT_FOUND.search(text):
        return AppState.BROKEN
    return AppState.DOWN
