"""Who may open a heygaia.link: access.evaluate over a link, a viewer and the clock.

Rules: (1) a live link opens for its owner at every access level, and for anyone else exactly when
its access is public or unlisted; a signed-out viewer of an owner-only link is told to sign in;
(2) a dead link (stopped, expired, taken down, suspended, its target deleted) opens for nobody but
its owner, and for the owner only when their own hand ended it (stopped, rotated, expired, their account removed).
Why: one decision serves every path, so a private file or brief is never served by one path that
another denies, and a taken-down link is closed for everyone.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.models.short_link_models import (
    LinkAccess,
    LinkDenial,
    LinkViewer,
    LinkViewerKind,
    RecordTarget,
    RevokeReason,
    ShortLink,
    ShortLinkTargetType,
)
from app.services.links.access import Denied, Granted, evaluate

NOW = datetime(2026, 12, 19, tzinfo=UTC)
HOUR_AGO = NOW - timedelta(hours=1)
OWNER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91dd"
TARGET = RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id="todo-1")
OWNER_ENDED = frozenset(
    {RevokeReason.OWNER, RevokeReason.ROTATED, RevokeReason.EXPIRED, RevokeReason.ACCOUNT_REMOVED}
)


def _link(
    access: LinkAccess, revoked: RevokeReason | None, expired: bool, suspended: bool
) -> ShortLink:
    return ShortLink(
        slug="abcdefghijk",
        user_id=OWNER,
        target=TARGET,
        access=access,
        revoked=revoked is not None,
        revoked_reason=revoked,
        expires_at=HOUR_AGO if expired else None,
        suspended=bool(suspended),
    )


def a_link_opens_for_exactly_who_the_rules_name(
    access: LinkAccess,
    revoked: RevokeReason | None,
    expired: bool,
    suspended: bool,
    viewer_kind: int,
) -> None:
    """Check evaluate grants and denies exactly as the sharing rules say, for every link state and viewer."""
    assert 0 <= viewer_kind <= 2
    link = _link(access, revoked, expired, suspended)
    viewer = LinkViewer(
        user_id=(OWNER, OTHER, None)[viewer_kind], ip="203.0.113.7", user_agent="Mozilla/5.0"
    )
    result = evaluate(link, viewer, NOW)
    live = revoked is None and not suspended and not expired
    owner = viewer_kind == 0
    if live:
        opens = owner or access in (LinkAccess.PUBLIC, LinkAccess.UNLISTED)
    else:
        opens = owner and (
            revoked in OWNER_ENDED or (revoked is None and expired and not suspended)
        )
    assert isinstance(result, Granted) == opens
    if isinstance(result, Granted) and owner:
        assert result.viewer_kind is LinkViewerKind.OWNER
    if live and not opens and viewer_kind == 2:
        assert isinstance(result, Denied) and result.denial is LinkDenial.SIGN_IN_REQUIRED
