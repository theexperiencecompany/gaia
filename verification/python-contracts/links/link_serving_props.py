"""How a link's bytes are served: the headers that keep a shared page away from the viewer's session.

Rules: for every render mode, requesting element and isolation setting, (1) a response is never a
cookie-setter and is always nosniff; (2) active HTML runs only inside an iframe, in a CSP sandbox
that never allows same-origin and frames only under the app, and any other request is redirected
to the link page with no body; (3) an SVG is inline only as an image, a PDF inline only when each
snapshot has its own host; everything else that is not plain text or an image downloads.
Why: a shared page must never run script with the viewer's GAIA session, so a malicious shared
file cannot read their account (apps/api/app/services/links/serving.py).
"""

from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.models.short_link_models import LinkSnapshot, RenderMode
from app.services.links import serving

FETCH_DESTS = (None, "iframe", "image", "document")


def a_shared_page_is_served_isolated_from_the_session(
    render: RenderMode, fetch_dest_index: int, isolated: bool
) -> None:
    """Check the content-origin response for any render mode keeps active content sandboxed."""
    assert 0 <= fetch_dest_index < len(FETCH_DESTS)
    fetch_dest = FETCH_DESTS[fetch_dest_index]
    snapshot = LinkSnapshot(
        filename="report.html", mime="text/html", size_bytes=10, render=render, content_id="c1"
    )
    with patch.object(serving, "isolates_each_snapshot", lambda: isolated):
        response = serving.snapshot_response(
            b"<p>x</p>", snapshot, fetch_dest, "https://l.test/abc"
        )
    headers = response.headers
    csp = headers.get("content-security-policy", "")
    disposition = headers.get("content-disposition", "")
    assert "set-cookie" not in headers
    if response.status_code == 302:
        assert render is RenderMode.FRAME_ACTIVE and fetch_dest != "iframe" and not response.body
        return
    assert headers.get("x-content-type-options") == "nosniff"
    assert "allow-same-origin" not in csp
    if render is RenderMode.FRAME_ACTIVE:
        assert fetch_dest == "iframe" and "sandbox" in csp and "frame-ancestors" in csp
    if render is RenderMode.IMAGE_SVG and not disposition.startswith("attachment"):
        assert fetch_dest == "image"
    if render is RenderMode.PDF and not disposition.startswith("attachment"):
        assert isolated and "frame-ancestors" in csp
