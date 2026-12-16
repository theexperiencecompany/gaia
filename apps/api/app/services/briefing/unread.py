"""The apps a brief could not read: which it names, and when it may stay quiet."""

from app.constants.integrations import ReadReason
from app.models.brief_payload_models import UnreadSource
from app.models.scout_models import ScoutOutcome, ScoutResult, ScoutSkipReason
from app.services.integrations.read_status import unread_integrations


async def unread_sources(user_id: str, results: list[ScoutResult]) -> list[UnreadSource]:
    """Return the apps this brief's scouts covered that GAIA cannot read now, as their records say.

    An app with no read-only tool is never named: reading it is not something that failed today.
    A sign-in this run found dead (a scope step-up, a token the store could not refresh) is
    named signed out, over any older issue the record holds; each app is named once.
    """
    covered = {r.integration_id for r in results}
    unread = {
        u.integration_id: UnreadSource(app=u.name, reason=u.reason)
        for u in await unread_integrations(user_id)
        if u.integration_id in covered and u.reason is not ReadReason.NO_READ_TOOLS
    }
    # This run's dead sign-in is the newer fact: it replaces whatever the record held.
    unread |= {
        r.integration_id: UnreadSource(app=r.app, reason=ReadReason.SIGNED_OUT)
        for r in results
        if r.skip_reason is ScoutSkipReason.SIGNED_OUT
    }
    return list(unread.values())


def mostly_unread(results: list[ScoutResult], unread: list[UnreadSource]) -> bool:
    """Say whether the brief could not read more of its apps than it read: such a day is never quiet."""
    return len(unread) > sum(r.outcome is not ScoutOutcome.SKIPPED for r in results)


def unnamed_unread(message: str, unread: list[str]) -> list[str]:
    """Return each unread app the written brief never names: the voice must name every one."""
    said = message.casefold()
    return [app for app in unread if app.casefold() not in said]
