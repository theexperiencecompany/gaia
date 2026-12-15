"""The apps a brief could not read: which it names, the one line that names them, and when it may stay quiet."""

from app.constants.briefing import (
    UNREAD_LINE,
    UNREAD_LINE_GROUP,
    UNREAD_LINE_REASONS,
    UNREAD_LINE_RECONNECT,
    UNREAD_LINE_SHOWN,
)
from app.constants.integrations import ReadReason
from app.models.brief_payload_models import UnreadSource
from app.models.scout_models import ScoutOutcome, ScoutResult, ScoutSkipReason
from app.services.briefing.formats import listed
from app.services.integrations.read_status import unread_integrations


async def unread_sources(user_id: str, results: list[ScoutResult]) -> list[UnreadSource]:
    """Return the apps this brief's scouts covered that GAIA cannot read now, as their records say.

    An app with no read-only tool is never named: reading it is not something that failed today.
    A sign-in this run found dead that the record does not say yet (a scope step-up, a token the
    store could not refresh) is named signed out too.
    """
    covered = {r.integration_id for r in results}
    recorded = [
        UnreadSource(app=u.name, reason=u.reason)
        for u in await unread_integrations(user_id)
        if u.integration_id in covered and u.reason is not ReadReason.NO_READ_TOOLS
    ]
    named = {source.app for source in recorded}
    signed_out_now = [
        UnreadSource(app=r.app, reason=ReadReason.SIGNED_OUT)
        for r in results
        if r.skip_reason is ScoutSkipReason.SIGNED_OUT and r.app not in named
    ]
    return [*recorded, *signed_out_now]


def mostly_unread(results: list[ScoutResult], unread: list[UnreadSource]) -> bool:
    """Say whether the brief could not read more of its apps than it read: such a day is never quiet."""
    return len(unread) > sum(r.outcome is not ScoutOutcome.SKIPPED for r in results)


def unread_line(unread: list[UnreadSource]) -> str | None:
    """Return the one line naming each unread app with its plain reason; None when every app was read.

    A signed-out app is named once, as signed out, whatever else also missed it.
    """
    signed_out = {s.app for s in unread if s.reason is ReadReason.SIGNED_OUT}
    groups: dict[str, list[str]] = {words: [] for words in UNREAD_LINE_REASONS.values()}
    for source in unread:
        if source.app in signed_out and source.reason is not ReadReason.SIGNED_OUT:
            continue
        apps = groups[UNREAD_LINE_REASONS[source.reason]]
        if source.app not in apps:
            apps.append(source.app)
    said = [
        UNREAD_LINE_GROUP.format(apps=listed(apps, UNREAD_LINE_SHOWN), reason=words)
        for words, apps in groups.items()
        if apps
    ]
    if not said:
        return None
    line = UNREAD_LINE.format(apps="; ".join(said))
    return line + UNREAD_LINE_RECONNECT if signed_out else line
