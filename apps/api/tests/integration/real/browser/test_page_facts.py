"""The driver's element facts in a real Chrome, judged by the final-step rule: every approval bypass the reviews found.

The page reads its own facts (driver.page.FACTS, FOCUSED_FACTS_SCRIPT) and
irreversible.final_kind decides, exactly as browser_act, Jev and browser_submit
do; only Browser-Use's numbering of elements is left out (the stack tier,
test_native_browser.py, drives that).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from playwright.async_api import Page, async_playwright
import pytest
import pytest_asyncio

from app.constants.browser_native import IrreversibleKind
from app.services.browser.native.driver.page import FACTS, FOCUSED_FACTS_SCRIPT, PageElement
from app.services.browser.native.irreversible import Gesture, final_kind, pressed_gestures
from tests.integration.real.browser._stack.fixture_site import BYPASS_PAGES, BypassCase
from tests.integration.real.browser._stack.stack import required_binary


@pytest_asyncio.fixture
async def page() -> AsyncIterator[Page]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            executable_path=required_binary("CHROMIUM_BIN", "google-chrome"), headless=True
        )
        yield await browser.new_page(viewport={"width": 1280, "height": 800})
        await browser.close()


async def _focused(page: Page) -> PageElement:
    return PageElement.model_validate(await page.evaluate(FOCUSED_FACTS_SCRIPT))


async def _fired(page: Page) -> bool:
    """Whether the page committed its final step: the gesture is a real bypass, not a dud."""
    return bool(await page.evaluate("window.__hit === true"))


async def _element(page: Page, selector: str) -> PageElement:
    return PageElement.model_validate(
        await page.locator(selector).evaluate(f"e => {{ {FACTS} return facts(e); }}")
    )


@pytest.mark.regression
@pytest.mark.parametrize("case", [c for c in BYPASS_PAGES.values() if c.gesture is Gesture.ENTER])
async def test_enter_on_what_has_focus_is_the_final_step_it_commits(
    page: Page, case: BypassCase
) -> None:
    await page.set_content(case.html)
    await page.wait_for_function("document.activeElement !== document.body")

    assert final_kind(await _focused(page), Gesture.ENTER) is case.kind
    await page.keyboard.press("Enter")
    assert await _fired(page)


@pytest.mark.regression
@pytest.mark.parametrize("case", [c for c in BYPASS_PAGES.values() if c.gesture is Gesture.CLICK])
async def test_a_click_on_the_control_is_the_final_step_it_commits(
    page: Page, case: BypassCase
) -> None:
    await page.set_content(case.html)

    assert final_kind(await _element(page, case.target), Gesture.CLICK) is case.kind
    await page.locator(case.target).click()
    assert await _fired(page)


@pytest.mark.regression
@pytest.mark.parametrize("name", ["focused-button", "shadow-button", "iframe-button"])
async def test_space_on_a_focused_button_is_the_final_step_it_commits(
    page: Page, name: str
) -> None:
    case = BYPASS_PAGES[name]
    await page.set_content(case.html)
    await page.wait_for_function("document.activeElement !== document.body")

    assert final_kind(await _focused(page), *pressed_gestures("Space")) is case.kind
    await page.keyboard.press("Space")
    assert await _fired(page)


@pytest.mark.regression
async def test_space_ticking_a_standalone_consent_box_is_agreeing(page: Page) -> None:
    await page.set_content(
        "<label><input type=checkbox id=c onchange='window.__hit = true'>"
        " I agree to the Terms of Service</label><script>c.focus()</script>"
    )

    assert final_kind(await _focused(page), *pressed_gestures(" ")) is IrreversibleKind.AGREE
    await page.keyboard.press("Space")
    assert await _fired(page)


async def test_a_field_is_named_by_its_label_never_by_what_was_typed_in_it(page: Page) -> None:
    await page.set_content("<label>Card holder <input id=f></label>")
    await page.fill("#f", "Ada Lovelace")

    assert (await _element(page, "#f")).label == "Card holder"


async def test_a_short_form_with_a_card_frame_submits_as_a_whole(page: Page) -> None:
    await page.set_content(
        "<form><input name=email type=text><iframe srcdoc='<input>'></iframe>"
        "<button>Done</button></form>"
    )

    assert final_kind(await _element(page, "button"), Gesture.CLICK) is IrreversibleKind.SUBMIT


async def test_nothing_focused_reads_as_nothing(page: Page) -> None:
    await page.set_content("<p>Hello</p>")

    assert await page.evaluate(FOCUSED_FACTS_SCRIPT) is None
