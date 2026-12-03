"""The click a browser_submit approval covers, found on the page as it is now.

The user approved a label, a site and a kind. The click runs only while the page
still shows all three: the browser is on that site, the element reads that label,
and irreversible.py finds it commits nothing beyond that kind. A browser this
process reattached has no numbers yet, so the element is found by its label.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.constants.browser_native import (
    SUBMIT_KIND_CHANGED,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_NOT_FOUND,
    SUBMIT_SITE_CHANGED,
    IrreversibleKind,
)
from app.services.browser.native.driver.page import PageElement
from app.services.browser.native.irreversible import Gesture, final_kind
from app.services.browser.native.live import NativeBrowser
from app.utils.sites import site_of


class ApprovalNoLongerHolds(Exception):
    """The page no longer shows what the user approved: nothing is clicked, and the message says why."""


@dataclass(frozen=True)
class SubmitApproval:
    """What the user approved in browser_submit's question."""

    index: int
    label: str
    site: str
    kind: IrreversibleKind


def _reads(element: PageElement, label: str) -> bool:
    return element.label.strip() == label.strip()


async def _reattached_index(browser: NativeBrowser, approval: SubmitApproval) -> int:
    """Read the page afresh and return the number of the one element reading the approved label."""
    await browser.driver.read()
    matches = [
        index
        for index, element in (await browser.driver.elements()).items()
        if _reads(element, approval.label)
    ]
    if len(matches) != 1:
        raise ApprovalNoLongerHolds(
            SUBMIT_NOT_FOUND.format(count=len(matches), site=approval.site, label=approval.label)
        )
    return matches[0]


async def approved_index(browser: NativeBrowser, approval: SubmitApproval) -> int:
    """Return the number of the element the approval covers on the page now; raise when the page left it."""
    actual_site = site_of(await browser.driver.url())
    if actual_site is None or actual_site != site_of(approval.site):
        raise ApprovalNoLongerHolds(
            SUBMIT_SITE_CHANGED.format(site=approval.site, actual=actual_site)
        )
    index = approval.index if browser.snapshotted else await _reattached_index(browser, approval)
    element = await browser.driver.element(index)
    if element is None or not _reads(element, approval.label):
        raise ApprovalNoLongerHolds(
            SUBMIT_LABEL_CHANGED.format(
                index=index, actual=element.label if element else "", label=approval.label
            )
        )
    kind = final_kind(element, Gesture.CLICK)
    if kind is not None and kind is not approval.kind:
        raise ApprovalNoLongerHolds(
            SUBMIT_KIND_CHANGED.format(
                index=index, label=approval.label, actual=kind.value, kind=approval.kind.value
            )
        )
    return index
