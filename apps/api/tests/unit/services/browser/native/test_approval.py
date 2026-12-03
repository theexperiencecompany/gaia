from __future__ import annotations

import pytest

from app.constants.browser_native import (
    SUBMIT_KIND_CHANGED,
    SUBMIT_LABEL_CHANGED,
    SUBMIT_NOT_FOUND,
    SUBMIT_SITE_CHANGED,
    IrreversibleKind,
)
from app.services.browser.native.approval import (
    ApprovalNoLongerHolds,
    SubmitApproval,
    approved_index,
)
from tests.unit.services.browser.native.conftest import FakeDriver, element, native_browser

_PAY = element("Pay $20", tag="button", input_type="")
_SEND = element("Send", tag="button", input_type="")


def _approval(index: int, label: str, kind: IrreversibleKind) -> SubmitApproval:
    return SubmitApproval(index=index, label=label, site="shop.test", kind=kind)


async def test_a_snapshotted_browser_clicks_the_approved_number() -> None:
    browser = native_browser(FakeDriver({4: _PAY, 7: _PAY}))
    browser.snapshotted = True
    assert await approved_index(browser, _approval(4, "Pay $20", IrreversibleKind.PAY)) == 4


async def test_a_reattached_browser_reads_the_page_and_finds_the_approved_label() -> None:
    """S5: a stale number from another process must not be trusted, nor the approval lost."""
    driver = FakeDriver({2: _SEND, 9: _PAY})
    browser = native_browser(driver)
    assert await approved_index(browser, _approval(2, "Pay $20", IrreversibleKind.PAY)) == 9
    assert driver.reads == 1


@pytest.mark.parametrize("indexes", [(), (3, 5)])
async def test_a_reattached_browser_with_no_single_match_clicks_nothing(
    indexes: tuple[int, ...],
) -> None:
    driver = FakeDriver(dict.fromkeys(indexes, _PAY))
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(native_browser(driver), _approval(3, "Pay $20", IrreversibleKind.PAY))
    expected = SUBMIT_NOT_FOUND.format(count=len(indexes), site="shop.test", label="Pay $20")
    assert str(refused.value) == expected


async def test_an_element_that_commits_more_than_was_approved_is_not_clicked() -> None:
    browser = native_browser(FakeDriver({4: _PAY}))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20", IrreversibleKind.SUBMIT))
    assert str(refused.value) == SUBMIT_KIND_CHANGED.format(
        index=4, label="Pay $20", actual="pay", kind="submit"
    )


async def test_an_element_the_rules_call_harmless_runs_under_any_approval() -> None:
    browser = native_browser(FakeDriver({4: element("Done", tag="button", input_type="")}))
    browser.snapshotted = True
    assert await approved_index(browser, _approval(4, "Done", IrreversibleKind.SUBMIT)) == 4


async def test_a_relabelled_element_is_not_clicked() -> None:
    browser = native_browser(FakeDriver({4: _SEND}))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20", IrreversibleKind.PAY))
    assert str(refused.value) == SUBMIT_LABEL_CHANGED.format(
        index=4, actual="Send", label="Pay $20"
    )


@pytest.mark.parametrize(
    ("url", "actual"), [("https://pay.test/checkout", "pay.test"), ("about:blank", None)]
)
async def test_a_page_off_the_approved_site_clicks_nothing(url: str, actual: str | None) -> None:
    browser = native_browser(FakeDriver({4: _PAY}, url=url))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20", IrreversibleKind.PAY))
    assert str(refused.value) == SUBMIT_SITE_CHANGED.format(site="shop.test", actual=actual)


async def test_an_element_that_is_gone_says_it_reads_nothing() -> None:
    browser = native_browser(FakeDriver({}))
    browser.snapshotted = True
    with pytest.raises(ApprovalNoLongerHolds) as refused:
        await approved_index(browser, _approval(4, "Pay $20", IrreversibleKind.PAY))
    assert str(refused.value) == SUBMIT_LABEL_CHANGED.format(index=4, actual="", label="Pay $20")
