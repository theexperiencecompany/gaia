"""Guessing lockout, reports, automatic suspension and admin takedown of heygaia.link links."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from app.config.settings import settings
from app.constants.email import SUPPORT_SENDER, EmailKind
from app.constants.short_links import (
    ACTIVE_CONTENT_REPORT_THRESHOLD,
    MAX_RESOLVE_MISSES,
    REPORT_THRESHOLD,
    RESOLVE_LOCKOUT_KEY,
    RESOLVE_MISS_KEY,
    RESOLVE_MISS_LOCKOUT_SECONDS,
    RESOLVE_MISS_WINDOW_SECONDS,
    TRUSTED_REPORTER_MIN_ACCOUNT_AGE_DAYS,
)
from app.db.redis import redis_cache
from app.db.repositories.link_reports import link_report_repository
from app.db.repositories.short_links import short_link_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.email_models import EmailMessage
from app.models.short_link_models import (
    LinkReport,
    RenderMode,
    ReportReason,
    RevokeReason,
    ShortLink,
    ShortLinkUpdate,
)
from app.services.analytics_service import capture
from app.services.email.service import send_email
from app.services.links.access import is_open
from app.services.links.content import delete_snapshot
from app.services.links.errors import LinkLookupLockedError
from app.services.links.urls import build_url
from app.services.support_service import SUPPORT_EMAILS
from app.utils.log_identifiers import hash_short_link_slug
from app.utils.timezone import as_utc
from shared.py.analytics import UserId
from shared.py.analytics.catalog.short_links import ShortLinkReported, ShortLinkTakenDown
from shared.py.wide_events import log

# Content that can phish or carry malware is suspended on fewer reports.
_ACTIVE_RENDERS = frozenset({RenderMode.FRAME_ACTIVE, RenderMode.DOWNLOAD})


async def refuse_when_locked_out(viewer: str) -> None:
    """Raise 429 while viewer is locked out for guessing slugs."""
    if await redis_cache.client.exists(RESOLVE_LOCKOUT_KEY.format(viewer=viewer)):
        raise LinkLookupLockedError()


async def record_miss(viewer: str, slug: str) -> None:
    """Count one unknown slug for viewer; past MAX_RESOLVE_MISSES distinct ones, lock them out."""
    key = RESOLVE_MISS_KEY.format(viewer=viewer)
    await redis_cache.client.sadd(key, hash_short_link_slug(slug))
    await redis_cache.client.expire(key, RESOLVE_MISS_WINDOW_SECONDS)
    if len(await redis_cache.client.smembers(key)) > MAX_RESOLVE_MISSES:
        await redis_cache.client.setex(
            RESOLVE_LOCKOUT_KEY.format(viewer=viewer), RESOLVE_MISS_LOCKOUT_SECONDS, "1"
        )
        log.warning("short_link.lookup_locked_out")
        raise LinkLookupLockedError()


def _threshold(link: ShortLink) -> int:
    active = link.snapshot is not None and link.snapshot.render in _ACTIVE_RENDERS
    if active and is_open(link.access):
        return ACTIVE_CONTENT_REPORT_THRESHOLD
    return REPORT_THRESHOLD


async def _email_support(subject: str, opening: str, link: ShortLink) -> None:
    """Email GAIA's support inboxes about a link; self-host has none, so the caller's log is all."""
    if not settings.deployment.gaia_support:
        return
    html = (
        f"<p>{build_url(link.slug)} {opening}</p>"
        f"<p>Owner: {link.user_id}. Type: {link.target.type.value}.</p>"
        "<p>Restore it with <code>apps/api/scripts/link_takedown.py --slug SLUG --restore</code>, "
        "or take it down with <code>--reason admin</code>.</p>"
    )
    for address in SUPPORT_EMAILS:
        await send_email(
            EmailMessage(sender=SUPPORT_SENDER, to=[address], subject=subject, html=html),
            kind=EmailKind.SUPPORT,
            user_id=None,
        )


async def _is_trusted(reporter_id: str | None) -> bool:
    """Whether a reporter's account is old enough that three of them are not cheap to make."""
    if reporter_id is None:
        return False
    account = await user_repository.get(reporter_id)
    created = as_utc(account.created_at) if account is not None else None
    established = datetime.now(UTC) - timedelta(days=TRUSTED_REPORTER_MIN_ACCOUNT_AGE_DAYS)
    return created is not None and created <= established


def _announce_taken_down(link: ShortLink, reason: Literal["reports_threshold", "admin"]) -> None:
    """Capture the link's removal: the one place short_link:taken_down is built."""
    capture(
        UserId(link.user_id), ShortLinkTakenDown(target_type=link.target.type.value, reason=reason)
    )


@unit_of_work
async def _suspend(link: ShortLink, reporters: int) -> None:
    await short_link_repository.update(
        link.slug, user_id=link.user_id, update=ShortLinkUpdate(suspended=True)
    )

    async def announce() -> None:
        _announce_taken_down(link, "reports_threshold")

    current_unit().after_commit(announce)
    log.error(
        "short_link.suspended",
        user_id=link.user_id,
        target_type=link.target.type.value,
        slug_hash=hash_short_link_slug(link.slug),
        reporters=reporters,
    )
    await _email_support(
        "A shared GAIA link was suspended", f"was suspended after {reporters} reports.", link
    )


async def _queue_review(link: ShortLink, reporters: int) -> None:
    log.warning(
        "short_link.review_requested",
        user_id=link.user_id,
        target_type=link.target.type.value,
        slug_hash=hash_short_link_slug(link.slug),
        reporters=reporters,
    )
    await _email_support(
        "A shared GAIA link needs review",
        f"was reported by {reporters} accounts too new to suspend it; it is still live.",
        link,
    )


@unit_of_work
async def report(
    link: ShortLink, reason: ReportReason, reporter_key: str, *, reporter_id: str | None
) -> None:
    """Record a report from reporter_id's account (None when signed out); enough trusted reporters suspend the link.

    Only accounts at least TRUSTED_REPORTER_MIN_ACCOUNT_AGE_DAYS old count toward
    suspension. When the threshold is reached by signed-in reporters who are not all
    trusted, the link stays live and support is asked to review it, once.
    """
    trusted = await _is_trusted(reporter_id)
    signed_in = reporter_id is not None
    added = await link_report_repository.add(
        LinkReport(
            slug=link.slug,
            reason=reason,
            reporter_key=reporter_key,
            signed_in=signed_in,
            trusted=trusted,
        )
    )
    if not added:
        return

    async def reported() -> None:
        capture(
            UserId(link.user_id),
            ShortLinkReported(
                target_type=link.target.type.value,
                reason=reason.value,
                reporter_signed_in=signed_in,
            ),
        )

    current_unit().after_commit(reported)
    if link.suspended or not signed_in:
        return
    threshold = _threshold(link)
    trusted_reporters = await link_report_repository.trusted_reporters(link.slug)
    if trusted_reporters >= threshold:
        await _suspend(link, trusted_reporters)
        return
    signed_in_reporters = await link_report_repository.signed_in_reporters(link.slug)
    if signed_in_reporters == threshold:
        await _queue_review(link, signed_in_reporters)


async def take_down(link: ShortLink) -> None:
    """Remove a link for breaking the terms: it dies for good and its file is deleted."""
    await short_link_repository.revoke(link.user_id, link.slug, RevokeReason.TAKEDOWN)
    if link.snapshot is not None:
        await delete_snapshot(link.user_id, link.snapshot)
    _announce_taken_down(link, "admin")


async def restore(link: ShortLink) -> None:
    """Lift a report suspension; a link already taken down stays dead with its file gone."""
    await short_link_repository.update(
        link.slug, user_id=link.user_id, update=ShortLinkUpdate(suspended=False)
    )
