"""The driver's element facts in a real Chrome, judged by the final-step rule: every approval bypass the reviews found.

The page reads its own facts (driver.page.FACTS, FOCUSED_FACTS_SCRIPT) and
irreversible.final_kind decides, exactly as browser_act, Jev and browser_submit
do; only Browser-Use's numbering of elements is left out (the stack tier,
test_native_browser.py, drives that).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import contextlib
from pathlib import Path

from playwright.async_api import Error as PlaywrightError, Page, async_playwright
from pydantic import TypeAdapter
import pytest
import pytest_asyncio
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route

from app.constants.browser_native import IrreversibleKind, UserOnlyStep
from app.services.browser.native.driver.page import (
    BLOCKING_FIELDS_SCRIPT,
    FACTS,
    FOCUSED_FACTS_SCRIPT,
    SIGN_IN_PAGE_SCRIPT,
    BlockingField,
    PageElement,
    SignInPage,
)
from app.services.browser.native.irreversible import (
    Gesture,
    accepted_terms,
    final_kind,
    pressed_gestures,
)
from app.services.browser.native.user_only import sign_in_refused, user_only_step
from tests.helpers import pick_free_port
from tests.integration.real.browser._stack.fixture_site import (
    BYPASS_PAGES,
    CAPTCHA_HEADING,
    INPLACE_LOGIN_BODY,
    INPLACE_LOGIN_ERROR,
    JOIN_BODY,
    JOIN_TERMS,
    BypassCase,
)
from tests.integration.real.browser._stack.local_server import serve_locally
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue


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


@pytest.mark.regression
async def test_a_light_sign_up_s_terms_box_waits_for_its_submit_which_accepts_the_terms(
    page: Page,
) -> None:
    await page.set_content(JOIN_BODY)
    await page.focus("#consent")
    box, sign_up = await _focused(page), await _element(page, "button")

    assert final_kind(box, Gesture.CLICK, *pressed_gestures(" ")) is None
    assert final_kind(sign_up, Gesture.CLICK) is IrreversibleKind.SUBMIT
    assert accepted_terms(sign_up) == (JOIN_TERMS,)
    await page.focus("#username")
    username = await _focused(page)
    assert final_kind(username, Gesture.ENTER) is IrreversibleKind.SUBMIT
    assert username.form is not None and username.form.default_button is not None
    assert accepted_terms(username.form.default_button) == (JOIN_TERMS,)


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


async def test_the_fixture_s_robot_box_reads_as_a_human_check(page: Page) -> None:
    await page.set_content(
        f"<h1>{CAPTCHA_HEADING}</h1><label><input type=checkbox id=robot> I'm not a robot</label>"
        "<div class=g-recaptcha><span id=anchor role=checkbox>Check</span></div>"
    )

    assert user_only_step(await _element(page, "#robot")) is UserOnlyStep.HUMAN_CHECK
    assert user_only_step(await _element(page, "#anchor")) is UserOnlyStep.HUMAN_CHECK


async def test_logging_in_by_click_or_enter_is_never_final(page: Page) -> None:
    """Regression: the-internet.herokuapp.com's login page, where the bench was asked to approve a login."""
    await page.set_content(
        "<form id=login action=/authenticate method=post>"
        "<label for=username>Username</label><input type=text id=username>"
        "<label for=password>Password</label><input type=password id=password>"
        "<button class=radius type=submit><i class='fa fa-2x fa-sign-in'> Login</i></button>"
        "</form><script>password.focus()</script>"
    )

    assert final_kind(await _element(page, "button"), Gesture.CLICK) is None
    assert final_kind(await _focused(page), Gesture.ENTER) is None


async def _site(request: Request) -> HTMLResponse:
    return HTMLResponse("<p>site</p>")


async def test_the_browser_s_certificate_warning_is_never_clicked_through(
    page: Page, tmp_path: Path
) -> None:
    port = pick_free_port()
    app = Starlette(routes=[Route("/", _site)])
    server = await serve_locally("untrusted site", app, port, issue(tmp_path, "localhost"))
    try:
        with contextlib.suppress(PlaywrightError):
            await page.goto(f"https://localhost:{port}/")
        await page.wait_for_selector("#proceed-link", state="attached")
        proceed = await _element(page, "#proceed-link")
    finally:
        await server.stop()

    assert user_only_step(proceed) is UserOnlyStep.SECURITY_WARNING
    assert proceed.error_code.startswith("NET::ERR_CERT")


async def test_a_wrong_password_answered_in_place_reads_as_refused(page: Page) -> None:
    await page.set_content(INPLACE_LOGIN_BODY)
    await page.fill("input[name=username]", "tomsmith")
    await page.fill("#password", "not-it")

    before = SignInPage.model_validate(await page.evaluate(SIGN_IN_PAGE_SCRIPT))
    await page.click("button")
    after = SignInPage.model_validate(await page.evaluate(SIGN_IN_PAGE_SCRIPT))

    assert sign_in_refused(before, moved=False) is None
    assert sign_in_refused(after, moved=False) is True
    assert INPLACE_LOGIN_ERROR in after.alert


async def test_a_required_field_left_empty_is_what_holds_the_form(page: Page) -> None:
    await page.set_content(
        "<form action=/apply/2><label>Full name <input name=name required></label>"
        "<label>City <input name=city required></label><button>Next</button></form>"
    )
    await page.fill("input[name=name]", "Ada Lovelace")
    await page.click("button")

    held = TypeAdapter(list[BlockingField]).validate_python(
        await page.evaluate(BLOCKING_FIELDS_SCRIPT)
    )

    assert [(field.label, field.missing) for field in held] == [("City", True)]
