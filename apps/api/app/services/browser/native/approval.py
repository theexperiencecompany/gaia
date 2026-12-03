"""The click a browser_submit approval covers, found on the page as it is now.

The user approved a label on a site. The click runs only while the page still
shows both: the browser is on that site and the element reads that label. A
browser this process reattached has no numbers yet, so the element is found by
its label. What the click commits (its final kind, the terms it accepts) is never
the model's word: the approval gate reads it off the same element (approved_target)
and asks by it, bound to the browser and the form values it was asked on.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.constants.browser_native import (
    NO_BROWSER_OPEN,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_NOT_FOUND,
    SUBMIT_SITE_CHANGED,
)
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.native.driver.page import PageDriver, PageElement
from app.services.browser.native.live import NativeBrowser, peeked_browser
from app.utils.sites import site_of


class ApprovalNoLongerHolds(Exception):
    """The page no longer shows what the user approved: nothing is clicked, and the message says why."""


@dataclass(frozen=True)
class SubmitApproval:
    """What the user approved in browser_submit's question: the element by number and label, on a site."""

    index: int
    label: str
    site: str


@dataclass(frozen=True)
class ApprovedTarget:
    """The element an approval covers, with the browser and the page state it was read on."""

    element: PageElement
    #: The host context it is on: an approval never carries over to another browser.
    session_id: str
    #: The page's URL and a digest of its field values (PageDriver.page_state).
    page_state: str


def _reads(element: PageElement, label: str) -> bool:
    return element.label.strip() == label.strip()


async def _reattached_index(driver: PageDriver, approval: SubmitApproval) -> int:
    """Read the page afresh and return the number of the one element reading the approved label."""
    await driver.read()
    matches = [
        index
        for index, element in (await driver.elements()).items()
        if _reads(element, approval.label)
    ]
    if len(matches) != 1:
        raise ApprovalNoLongerHolds(
            SUBMIT_NOT_FOUND.format(count=len(matches), site=approval.site, label=approval.label)
        )
    return matches[0]


async def _approved_element(
    driver: PageDriver, snapshotted: bool, approval: SubmitApproval
) -> tuple[int, PageElement]:
    """Return the number and facts of the element the approval covers on the page now; raise when the page left it."""
    actual_site = site_of(await driver.url())
    if actual_site is None or actual_site != site_of(approval.site):
        raise ApprovalNoLongerHolds(
            SUBMIT_SITE_CHANGED.format(site=approval.site, actual=actual_site)
        )
    index = approval.index if snapshotted else await _reattached_index(driver, approval)
    element = await driver.element(index)
    if element is None or not _reads(element, approval.label):
        raise ApprovalNoLongerHolds(
            SUBMIT_LABEL_CHANGED.format(
                index=index, actual=element.label if element else "", label=approval.label
            )
        )
    return index, element


async def approved_index(browser: NativeBrowser, approval: SubmitApproval) -> int:
    """Return the number of the element the approval covers on the page now; raise when the page left it."""
    index, _ = await _approved_element(browser.driver, browser.snapshotted, approval)
    return index


async def approved_target(
    user_id: str, conversation_id: str, approval: SubmitApproval
) -> ApprovedTarget:
    """Read the element the approval covers on the conversation's live browser, changing nothing about it.

    Raises BrowserNotOpen with no live browser, ApprovalNoLongerHolds when the page left the element.
    """
    async with peeked_browser(user_id, conversation_id) as peek:
        if peek is None:
            raise BrowserNotOpen(NO_BROWSER_OPEN)
        _, element = await _approved_element(peek.driver, peek.snapshotted, approval)
        return ApprovedTarget(element, peek.session_id, await peek.driver.page_state())
