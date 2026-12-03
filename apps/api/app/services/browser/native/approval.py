"""The click a browser_submit approval covers, found on the page as it is now.

The user approved a label on a site. The click runs only while the page still
shows both: the browser is on that site and the element reads that label. A
browser this process reattached has no numbers yet, so the element is found by
its label. What the click commits (its final kind) is never the model's word:
the approval gate reads it off the same element (submit_kind) and asks by it.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.constants.browser_native import (
    NO_BROWSER_OPEN,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_NOT_FOUND,
    SUBMIT_SITE_CHANGED,
    IrreversibleKind,
)
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.native.driver.page import PageElement
from app.services.browser.native.irreversible import Gesture, final_kind
from app.services.browser.native.live import BrowserOwner, NativeBrowser, attached_browser
from app.utils.sites import site_of


class ApprovalNoLongerHolds(Exception):
    """The page no longer shows what the user approved: nothing is clicked, and the message says why."""


@dataclass(frozen=True)
class SubmitApproval:
    """What the user approved in browser_submit's question: the element by number and label, on a site."""

    index: int
    label: str
    site: str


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


async def _approved_element(
    browser: NativeBrowser, approval: SubmitApproval
) -> tuple[int, PageElement]:
    """Return the number and facts of the element the approval covers on the page now; raise when the page left it."""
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
    return index, element


async def approved_index(browser: NativeBrowser, approval: SubmitApproval) -> int:
    """Return the number of the element the approval covers on the page now; raise when the page left it."""
    index, _ = await _approved_element(browser, approval)
    return index


async def submit_kind(owner: BrowserOwner, approval: SubmitApproval) -> IrreversibleKind | None:
    """Return what clicking the approved element on the owner's live browser commits now; None when the rules call it harmless.

    Raises BrowserNotOpen with no browser, ApprovalNoLongerHolds when the page left the element.
    """
    browser = await attached_browser(owner)
    if browser is None:
        raise BrowserNotOpen(NO_BROWSER_OPEN)
    async with browser.in_use():
        _, element = await _approved_element(browser, approval)
    return final_kind(element, Gesture.CLICK)
