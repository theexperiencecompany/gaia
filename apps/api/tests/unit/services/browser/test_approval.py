from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

import pytest

from app.constants.browser import (
    NO_BROWSER_OPEN,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_NOT_FOUND,
    SUBMIT_SITE_CHANGED,
)
from app.services.browser import approval
from app.services.browser.approval import (
    ApprovalNoLongerHolds,
    ApprovedTarget,
    SubmitApproval,
    approved_index,
    approved_target,
)
from app.services.browser.driver.page import PageDriver
from app.services.browser.exceptions import BrowserNotOpen
from app.services.browser.live import BrowserPeek
from tests.unit.services.browser.conftest import FakeDriver, element, live_browser

_PAY = element("Pay $20", tag="button", input_type="")
_SEND = element("Send", tag="button", input_type="")


def _approval(index: int, label: str) -> SubmitApproval:
    return SubmitApproval(index=index, label=label, site="shop.test")


async def test_a_snapshotted_browser_clicks_the_approved_number() -> None:
    browser = live_browser(FakeDriver({4: _PAY, 7: _PAY}))
    browser.snapshotted = True
    assert await approved_index(browser, _approval(4, "Pay $20")) == 4


async def test_a_reattached_browser_reads_the_page_and_finds_the_approved_label() -> None:
    """S5: a stale number from another process must not be trusted, nor the approval lost."""
    driver = FakeDriver({2: _SEND, 9: _PAY})
    browser = live_browser(driver)
    assert await approved_index(browser, _approval(2, "Pay $20")) == 9
    assert driver.reads == 1


@pytest.mark.parametrize("indexes", [(), (3, 5)])
async def test_a_reattached_browser_with_no_single_match_clicks_nothing(
    indexes: tuple[int, ...],
) -> None:
    driver = FakeDriver(dict.fromkeys(indexes, _PAY))
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(live_browser(driver), _approval(3, "Pay $20"))
    expected = SUBMIT_NOT_FOUND.format(count=len(indexes), site="shop.test", label="Pay $20")
    assert str(refused.value) == expected


async def test_a_relabelled_element_is_not_clicked() -> None:
    browser = live_browser(FakeDriver({4: _SEND}))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20"))
    assert str(refused.value) == SUBMIT_LABEL_CHANGED.format(
        index=4, actual="Send", label="Pay $20"
    )


@pytest.mark.parametrize(
    ("url", "actual"), [("https://pay.test/checkout", "pay.test"), ("about:blank", None)]
)
async def test_a_page_off_the_approved_site_clicks_nothing(url: str, actual: str | None) -> None:
    browser = live_browser(FakeDriver({4: _PAY}, url=url))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20"))
    assert str(refused.value) == SUBMIT_SITE_CHANGED.format(site="shop.test", actual=actual)


async def test_an_element_that_is_gone_says_it_reads_nothing() -> None:
    browser = live_browser(FakeDriver({}))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20"))
    assert str(refused.value) == SUBMIT_LABEL_CHANGED.format(index=4, actual="", label="Pay $20")


def _peeking(peek: BrowserPeek | None, monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def peeked(user_id: str, conversation_id: str) -> AsyncIterator[BrowserPeek | None]:
        assert (user_id, conversation_id) == ("u1", "c1")
        yield peek

    monkeypatch.setattr(approval, "peeked_browser", peeked)


async def test_an_approval_with_no_live_browser_says_none_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _peeking(None, monkeypatch)
    with pytest.raises(BrowserNotOpen) as refused:
        await approved_target("u1", "c1", _approval(4, "Pay $20"))
    assert str(refused.value) == NO_BROWSER_OPEN


async def test_the_target_of_an_approval_carries_its_element_session_and_page_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = FakeDriver({4: _PAY, 7: _PAY})
    driver.form_state = "card-filled"
    _peeking(BrowserPeek("s1", cast(PageDriver, driver), snapshotted=True), monkeypatch)
    target = await approved_target("u1", "c1", _approval(4, "Pay $20"))
    assert target == ApprovedTarget(_PAY, "s1", "https://shop.test/cart#card-filled")
