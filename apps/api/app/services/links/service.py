"""Mint, open, change and revoke heygaia.link links, for every target type alike.

Two ways a link comes to exist, with one rule between them: sharing is the
owner's call. share is the owner asking for a link (the share menu) and always
yields one. attach_link is GAIA attaching a link to something it hands over (a
file it wrote, a finished todo, a workflow result, a brief): it opens for the
owner alone until they widen it, it never re-shares a target the owner turned
off, let expire, or GAIA took down, and a failed mint costs only the link, never
the message carrying it. What a model is told is a placeholder (placeholders.py),
never the URL.

Per-type facts live in the registry; nothing here branches on a target type.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import secrets
from types import MappingProxyType

from app.db.repositories.errors import RepositoryError
from app.db.repositories.short_links import short_link_repository
from app.db.unit_of_work import unit_of_work
from app.models.short_link_models import (
    LinkAccess,
    LinkDenial,
    LinkEnvelope,
    LinkSettings,
    LinkSettingsUpdate,
    LinkSnapshot,
    LinkState,
    LinkTarget,
    LinkViewer,
    LinkViewerKind,
    PublicShortLinkView,
    RevokeReason,
    ShortLink,
    ShortLinkResponse,
    ShortLinkTargetType,
    ShortLinkUpdate,
)
from app.services.account_deletion.lock import is_being_deleted
from app.services.analytics_service import analytics_day_start, capture
from app.services.links.access import (
    SHARING_OFF,
    Denied,
    dead_state,
    evaluate,
    link_state,
    servable_content,
)
from app.services.links.content import (
    delete_snapshot,
    framed_content,
    publish,
    unchanged,
)
from app.services.links.errors import LinkDeniedError, LinkTargetNotFoundError
from app.services.links.metrics import LINK_MINT_TOTAL, LinkMintOutcome
from app.services.links.registry import REGISTRY
from app.services.links.spec import ExportedFile
from app.services.links.urls import build_url
from app.utils.errors import AppError
from app.utils.log_identifiers import hash_link_viewer, hash_short_link_slug
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.short_links import (
    ShortLinkAccessChanged,
    ShortLinkCreated,
    ShortLinkDenialReason,
    ShortLinkDenied,
    ShortLinkOpened,
    ShortLinkRevoked,
    ShortLinkRotated,
)
from shared.py.wide_events import log

LINK_NOT_FOUND = "Link not found"


# The slug is the capability for unlisted links, so it must survive guessing:
# 11 base62 chars ≈ 65 bits; rate limits close enumeration, not length.
# Lengthening later is safe: resolution is an exact match.
SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
SLUG_LENGTH = 11

# Cap on random-slug attempts. Exhausting it means the unique index is missing,
# which must fail loudly rather than silently reuse a slug.
MAX_SLUG_ATTEMPTS = 10


# The newest link to a target revoked for one of these means sharing is off until the owner shares again.
class ShortLinkExhaustedError(RuntimeError):
    """A unique slug could not be minted within MAX_SLUG_ATTEMPTS."""


# What failing to mint looks like; reading the target (a storage outage) is not one, and propagates.
_MINT_ERRORS = (RepositoryError, ShortLinkExhaustedError)


def _random_slug() -> str:
    return "".join(secrets.choice(SLUG_ALPHABET) for _ in range(SLUG_LENGTH))


def link_response(link: ShortLink) -> ShortLinkResponse:
    snapshot = link.snapshot
    restricted = snapshot is not None and snapshot.restricted_by is not None
    return ShortLinkResponse(
        url=build_url(link.slug),
        slug=link.slug,
        access=link.access,
        expires_at=link.expires_at,
        content_max_access=snapshot.max_access if snapshot and restricted else None,
    )


def _now() -> datetime:
    return datetime.now(UTC)


async def _snapshot_for(user_id: str, target: LinkTarget) -> LinkSnapshot | None:
    """Publish the target's bytes when its type serves any; raise when the owner has no such target."""
    spec = REGISTRY[target.type]
    if spec.source is None:
        if await spec.preview(user_id, target, None) is None:
            raise LinkTargetNotFoundError()
        return None
    source = await spec.source(user_id, target)
    if source is None:
        raise LinkTargetNotFoundError()
    return await publish(user_id, target.type, source)


async def _release_snapshot(user_id: str, snapshot: LinkSnapshot | None) -> None:
    """Delete a snapshot's bytes once no live link pins them."""
    if snapshot is None or snapshot.content_id is None:
        return
    if await short_link_repository.live_pins_content(snapshot.content_id):
        return
    await delete_snapshot(user_id, snapshot)


async def _insert(user_id: str, with_slug: Callable[[str], ShortLink]) -> ShortLink | None:
    """Insert the link with_slug makes under a fresh slug; None when a concurrent mint already made the target's live link."""
    for _ in range(MAX_SLUG_ATTEMPTS):
        candidate = with_slug(_random_slug())
        minted = await short_link_repository.insert_unless_taken(candidate)
        if minted is None:
            # A deleted target's cleared key never conflicts, so its conflict was the slug.
            target = candidate.live_target
            if target is not None and await short_link_repository.get_live_for_target(
                user_id, target
            ):
                return None
            continue
        LINK_MINT_TOTAL.labels(LinkMintOutcome.MINTED).inc()
        return minted
    log.error("short_link.slug_exhausted", user_id=user_id)
    raise ShortLinkExhaustedError(
        f"Could not mint a unique slug for user {user_id} after {MAX_SLUG_ATTEMPTS} attempts"
    )


async def _live_link(user_id: str, target: LinkTarget) -> ShortLink | None:
    """Return the target's live link; an expired one is revoked here so the next share mints afresh."""
    live = await short_link_repository.get_live_for_target(user_id, target)
    if live is None or dead_state(live, _now()) is not LinkDenial.EXPIRED:
        return live
    await short_link_repository.revoke(user_id, live.slug, RevokeReason.EXPIRED)
    await _release_snapshot(user_id, live.snapshot)
    return None


async def share(
    user_id: str,
    target: LinkTarget,
    link_settings: LinkSettings,
    *,
    gaia_attached: bool = False,
) -> ShortLink:
    """Return the target's live link, minting one with link_settings when none is live.

    The owner sharing (callers prove nothing; the spec's read under user_id is
    the ownership check) is the only path that re-enables a target they stopped
    sharing. Idempotent: racing callers all get the one live link.
    """
    existing = await _live_link(user_id, target)
    if existing is not None:
        return existing
    snapshot = await _snapshot_for(user_id, target)

    def fresh_link(slug: str) -> ShortLink:
        return ShortLink(
            slug=slug,
            user_id=user_id,
            target=target,
            access=link_settings.access,
            expires_at=link_settings.expires_at,
            snapshot=snapshot,
        )

    try:
        minted = await _insert(user_id, fresh_link)
    except Exception:
        # The bytes were published for this link alone; nothing will ever point at them.
        await _release_snapshot(user_id, snapshot)
        raise
    if minted is None:
        # Lost a concurrent mint: the winner's link is the one live link, and the snapshot just
        # published belongs to nobody.
        await _release_snapshot(user_id, snapshot)
        return await share(user_id, target, link_settings)
    capture(
        UserId(user_id),
        ShortLinkCreated(
            target_type=target.type.value,
            access=minted.access.value,
            origin="gaia_attached" if gaia_attached else "owner_share",
            has_expiry=minted.expires_at is not None,
        ),
    )
    return minted


async def live_share_link(user_id: str, target: LinkTarget) -> ShortLink | None:
    """Return the owner's live link to a target, or None when it is not shared. Never mints."""
    return await _live_link(user_id, target)


async def _refresh_snapshot(link: ShortLink) -> None:
    """Point a live file link at the file as it is now, when its bytes changed."""
    spec, target = REGISTRY[link.target.type], link.live_target
    if spec.source is None or target is None:
        return
    source = await spec.source(link.user_id, target)
    if source is None or unchanged(link.snapshot, source):
        return
    fresh = await publish(link.user_id, link.target.type, source)
    moved = await short_link_repository.update_live(
        link.user_id, link.slug, ShortLinkUpdate(snapshot=fresh)
    )
    # A link revoked meanwhile (a rotation carrying the old file forward) keeps it; the fresh one is nobody's.
    await _release_snapshot(link.user_id, link.snapshot if moved is not None else fresh)


async def attach_link(
    user_id: str, target: LinkTarget, access: LinkAccess = LinkAccess.OWNER
) -> ShortLink | None:
    """Return the link GAIA attaches to something it hands the owner, or None.

    A new link opens at access (the owner alone, by default) until they widen it; a live
    one is reused, its file moved to the file as it is now. None when sharing is off for
    the target (revoked by the owner, expired or taken down) or the mint itself failed.
    """
    try:
        latest = await short_link_repository.get_latest_for_target(user_id, target)
        state = link_state(latest, _now()) if latest is not None else None
        if state in SHARING_OFF:
            log.info("short_link.sharing_disabled", user_id=user_id, target_type=target.type.value)
            return None
        if latest is not None and state is LinkState.LIVE:
            await _refresh_snapshot(latest)
            return latest
        return await share(user_id, target, LinkSettings(access=access), gaia_attached=True)
    except _MINT_ERRORS as exc:
        LINK_MINT_TOTAL.labels(LinkMintOutcome.FAILED).inc()
        log.error(
            "short_link.mint_failed",
            user_id=user_id,
            target_type=target.type.value,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return None


async def _owned_live(user_id: str, slug: str) -> ShortLink:
    link = await short_link_repository.get_by_slug(slug)
    if link is None or link.user_id != user_id or dead_state(link, _now()) is not None:
        raise LinkTargetNotFoundError(message=LINK_NOT_FOUND)
    return link


async def update_settings(user_id: str, slug: str, change: LinkSettingsUpdate) -> ShortLink:
    """Change who a live link opens for, or its expiry; an omitted field keeps its value."""
    link = await _owned_live(user_id, slug)
    if change.expires_at is not None and change.expires_at <= _now():
        raise AppError(
            message="That expiry is already in the past",
            fix="Pick a time from now on, or no expiry",
            status_code=422,
            code="link_expiry_in_past",
        )
    if not change.model_fields_set:
        raise AppError(message="Nothing to change", status_code=422, code="link_settings_empty")
    update = ShortLinkUpdate.model_validate(change.model_dump(exclude_unset=True))
    updated = await short_link_repository.update_live(user_id, slug, update)
    if updated is None:
        raise LinkTargetNotFoundError(message=LINK_NOT_FOUND)
    if updated.access != link.access:
        capture(
            UserId(user_id),
            ShortLinkAccessChanged(
                target_type=link.target.type.value,
                from_access=link.access.value,
                to_access=updated.access.value,
            ),
        )
    return updated


@unit_of_work
async def _replace(user_id: str, slug: str) -> ShortLink:
    """Revoke the link at slug and mint its successor under a new slug, together."""
    revoked = await short_link_repository.revoke(user_id, slug, RevokeReason.ROTATED)
    if revoked is None:
        raise LinkTargetNotFoundError(message=LINK_NOT_FOUND)
    # The revoked doc, not the read before it: a refresh in between may have moved the file on.
    minted = await _insert(
        user_id,
        lambda new_slug: revoked.model_copy(
            update={
                "slug": new_slug,
                "created_at": _now(),
                "updated_at": None,
                "revoked": False,
                "revoked_at": None,
                "revoked_reason": None,
            }
        ),
    )
    if minted is None:
        raise AppError(
            message="This was shared again while the link was being replaced",
            fix="Reload to see its current link",
            status_code=409,
            code="link_rotate_conflict",
        )
    return minted


async def rotate(user_id: str, slug: str) -> ShortLink:
    """Replace a live link with a new URL carrying the same settings and file; the old URL dies."""
    link = await _owned_live(user_id, slug)
    minted = await _replace(user_id, slug)
    capture(
        UserId(user_id),
        ShortLinkRotated(target_type=link.target.type.value, access=link.access.value),
    )
    return minted


async def stop_sharing(user_id: str, target: LinkTarget) -> bool:
    """Turn sharing off for a target on its owner's behalf: its live link dies at once.

    The revoked link stays on record as the target's newest, which is what
    stops attach_link from handing out a fresh one. Idempotent; False
    when the target had no live link to revoke.
    """
    live = await short_link_repository.get_live_for_target(user_id, target)
    if live is None:
        return False
    revoked = await short_link_repository.revoke(user_id, live.slug, RevokeReason.OWNER)
    if revoked is None:
        return False
    await _release_snapshot(user_id, live.snapshot)
    log.set(short_link={"slug_hash": hash_short_link_slug(live.slug)})
    _announce_revoked(user_id, target.type, RevokeReason.OWNER)
    return True


def _announce_revoked(user_id: str, target_type: ShortLinkTargetType, reason: RevokeReason) -> None:
    """Capture a link turned off by its owner or with their account: the one place short_link:revoked is built."""
    capture(UserId(user_id), ShortLinkRevoked(target_type=target_type.value, reason=reason.value))


async def revoke_deleted_targets(user_id: str, targets: list[LinkTarget]) -> int:
    """Kill every live link to targets their owner deleted, and delete the snapshots they pinned.

    The one place a deleted source takes its links along: a snapshot outlives
    its file by design, so only this revocation stops it serving.
    """
    revoked = 0
    for link in await short_link_repository.live_for_targets(user_id, targets):
        if await short_link_repository.revoke(user_id, link.slug, RevokeReason.TARGET_DELETED):
            await _release_snapshot(user_id, link.snapshot)
            revoked += 1
    return revoked


async def revoke_all_links_for_user(user_id: str) -> int:
    """Kill every live link a user owns and delete the snapshots they pinned; the count killed.

    For removing the user's account: GAIA attaches no new link to their targets afterwards. Idempotent.
    """
    revoked = 0
    for link in await short_link_repository.live_for_owner(user_id):
        if await short_link_repository.revoke(user_id, link.slug, RevokeReason.ACCOUNT_REMOVED):
            await _release_snapshot(user_id, link.snapshot)
            _announce_revoked(user_id, link.target.type, RevokeReason.ACCOUNT_REMOVED)
            revoked += 1
    log.set(short_link={"revoked_for_account": revoked})
    return revoked


async def revoke_conversation_links(user_id: str, conversation_id: str) -> None:
    """Kill the links to everything a conversation held, before the conversation's things are deleted."""
    for spec in REGISTRY.values():
        if spec.in_conversation is not None:
            await revoke_deleted_targets(
                user_id, await spec.in_conversation(user_id, conversation_id)
            )


def _served(link: ShortLink) -> ShortLink:
    """Return the link as it may serve its snapshot: no bytes once it is dead or wider than they allow.

    A dead link opens only for its owner, and its bytes may already be deleted.
    """
    snapshot = link.snapshot
    if snapshot is None or servable_content(link, _now()) is not None:
        return link
    return link.model_copy(update={"snapshot": snapshot.model_copy(update={"content_id": None})})


def _viewer_key(viewer: LinkViewer) -> str:
    return viewer.user_id or hash_link_viewer(viewer.ip, viewer.user_agent)


def _day_dedupe(slug: str, viewer: LinkViewer, what: str) -> Dedupe:
    day = analytics_day_start(_now())
    return Dedupe(
        key=f"{hash_short_link_slug(slug)}:{_viewer_key(viewer)}:{what}:{day.date().isoformat()}",
        occurred_at=day,
    )


def _denied(viewer: LinkViewer, denial: LinkDenial) -> LinkDeniedError:
    signed_in_as = viewer.signed_in_as if denial is LinkDenial.FORBIDDEN else None
    return LinkDeniedError.for_denial(denial, signed_in_as=signed_in_as)


async def get_link(slug: str) -> ShortLink | None:
    return await short_link_repository.get_by_slug(slug)


@dataclass(frozen=True, slots=True)
class _GrantedView:
    link: ShortLink
    target: LinkTarget
    viewer_kind: LinkViewerKind
    view: PublicShortLinkView


async def _decide(link: ShortLink | None, viewer: LinkViewer) -> _GrantedView | LinkDenial:
    """Return what viewer sees of link, or why they may not open it."""
    if link is None:
        return LinkDenial.NOT_FOUND
    decision = evaluate(link, viewer, _now())
    if isinstance(decision, Denied):
        return decision.denial
    if await is_being_deleted(link.user_id):
        return LinkDenial.TARGET_DELETED
    target = link.live_target
    if target is None:
        return LinkDenial.TARGET_DELETED
    served = _served(link)
    view = await REGISTRY[target.type].project(served, target, decision.viewer_kind)
    if view is None:
        return LinkDenial.TARGET_DELETED
    return _GrantedView(served, target, decision.viewer_kind, view)


async def _granted_view(link: ShortLink | None, viewer: LinkViewer) -> _GrantedView:
    decided = await _decide(link, viewer)
    if isinstance(decided, LinkDenial):
        raise _denied(viewer, decided)
    return decided


async def resolve(link: ShortLink | None, viewer: LinkViewer) -> LinkEnvelope:
    """Open a link for viewer, or raise the denial they see. A read: counts neither an open nor a denial.

    The target is read under the owner on the link doc, only through its type's
    projection. A target the owner has since deleted is TARGET_DELETED.
    """
    return _envelope(await _granted_view(link, viewer))


def _envelope(granted: _GrantedView) -> LinkEnvelope:
    link, kind, now = granted.link, granted.viewer_kind, _now()
    return LinkEnvelope(
        access=link.access,
        target_type=link.target.type,
        view=granted.view,
        content=framed_content(link, now),
        downloadable=servable_content(link, now) is not None,
        is_owner=kind is LinkViewerKind.OWNER,
        owner_target=granted.target if kind is LinkViewerKind.OWNER else None,
    )


# A link that exists is never NOT_FOUND, so that denial is never counted.
_DENIAL_REASONS: Mapping[LinkDenial, ShortLinkDenialReason] = MappingProxyType(
    {
        LinkDenial.REVOKED: "revoked",
        LinkDenial.EXPIRED: "expired",
        LinkDenial.REMOVED: "removed",
        LinkDenial.TARGET_DELETED: "target_deleted",
        LinkDenial.SIGN_IN_REQUIRED: "sign_in_required",
        LinkDenial.FORBIDDEN: "forbidden",
    }
)


def _count_denial(link: ShortLink, viewer: LinkViewer, denial: LinkDenial) -> None:
    reason = _DENIAL_REASONS[denial]
    capture(
        UserId(link.user_id),
        ShortLinkDenied(target_type=link.target.type.value, reason=reason),
        _day_dedupe(link.slug, viewer, reason),
    )


def _count_open(granted: _GrantedView, viewer: LinkViewer) -> None:
    link = granted.link
    capture(
        UserId(link.user_id),
        ShortLinkOpened(
            target_type=link.target.type.value,
            access=link.access.value,
            viewer_signed_in=viewer.user_id is not None,
        ),
        _day_dedupe(link.slug, viewer, "opened"),
    )


async def record_open(link: ShortLink | None, viewer: LinkViewer) -> LinkEnvelope:
    """Open a link from the viewer's browser: the one read that counts an open or a denial for its owner.

    Only the browser carries the viewer's session, so only it tells a viewer
    apart; every other read (the page's server render, unfurls, tokens,
    downloads) counts nothing. A recipient's open and a denial count at most
    once a day per viewer; the owner and unfurl bots never count.
    """
    decided = await _decide(link, viewer)
    if isinstance(decided, LinkDenial):
        if link is not None:
            _count_denial(link, viewer, decided)
        raise _denied(viewer, decided)
    log.set(short_link={"viewer_kind": decided.viewer_kind.value})
    if decided.viewer_kind is LinkViewerKind.RECIPIENT:
        _count_open(decided, viewer)
    return _envelope(decided)


async def openable_link(link: ShortLink | None, viewer: LinkViewer) -> ShortLink:
    """Return the link when viewer may open it; raise the denial they see otherwise."""
    return (await _granted_view(link, viewer)).link


async def export_target(link: ShortLink) -> ExportedFile:
    """Return what an opened link points at as a file to save; NOT_FOUND when its kind prints none."""
    target = link.live_target
    if target is None:
        raise LinkDeniedError.for_denial(LinkDenial.TARGET_DELETED)
    export = REGISTRY[target.type].export
    if export is None:
        raise LinkDeniedError.for_denial(LinkDenial.NOT_FOUND)
    return await export(link.user_id, target)
