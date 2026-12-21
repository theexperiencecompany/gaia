"""The apps a brief could not read: which it names and why, and whether the written brief names them.

Read from this brief's own scout results, one state per app: a utility or quiet app is never named,
and an app the brief simply ran out of time for is not called unreadable.
"""

from collections.abc import Sequence

from app.constants.integrations import ReadReason
from app.models.brief_payload_models import UnreadSource
from app.models.scout_models import AppState, ScoutResult

#: The reason each unread state is named with.
_REASONS = {
    AppState.SIGNED_OUT: ReadReason.SIGNED_OUT,
    AppState.NOT_SHARED: ReadReason.NOT_SHARED,
    AppState.BROKEN: ReadReason.READ_FAILED,
    AppState.DOWN: ReadReason.DOWN,
}


def unread_sources(results: Sequence[ScoutResult]) -> list[UnreadSource]:
    """Return each app this brief's scouts could not read, once, with why."""
    named: dict[str, UnreadSource] = {}
    for result in results:
        reason = _REASONS.get(result.state)
        if reason is not None:
            named[result.integration_id] = UnreadSource(
                app=result.app, reason=reason, down_days=result.down_days
            )
    return list(named.values())


def unnamed_unread(message: str, unread: Sequence[str]) -> list[str]:
    """Return each unread app the written brief never names: the voice must name every one."""
    said = message.casefold()
    return [app for app in unread if app.casefold() not in said]
