"""The gate's element facts in a real Chrome, judged by the final-step rule: every approval bypass the reviews found.

The page reads the facts the host's gate reads (CLICKED_FACTS_FUNCTION on what a click
lands on, FOCUSED_ELEMENT_SCRIPT for what Enter or Space reaches) and
irreversible.final_kind decides, as the gate does; the CDP proxy around them is
test_cdp_gate.py's.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import contextlib
from pathlib import Path

from playwright.async_api import Error as PlaywrightError, Page, async_playwright
import pytest
import pytest_asyncio
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route

from app.browser_host.elements import PageElement
from app.browser_host.irreversible import Gesture, accepted_terms, final_kind
from app.browser_host.page_inspector import CLICKED_FACTS_FUNCTION, FOCUSED_ELEMENT_SCRIPT
from app.browser_host.user_only import user_only_step
from app.constants.browser import IrreversibleKind, UserOnlyStep
from tests.helpers import pick_free_port
from tests.integration.real.browser._stack.fixture_site import (
    BYPASS_PAGES,
    CAPTCHA_HEADING,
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


async def _focused_facts(page: Page) -> object:
    focused = await page.evaluate_handle(FOCUSED_ELEMENT_SCRIPT)
    return await focused.evaluate(f"e => e && ({CLICKED_FACTS_FUNCTION}).call(e)")


async def _focused(page: Page) -> PageElement:
    return PageElement.model_validate(await _focused_facts(page))


async def _fired(page: Page) -> bool:
    """Whether the page committed its final step: the gesture is a real bypass, not a dud."""
    return bool(await page.evaluate("window.__hit === true"))


async def _element(page: Page, selector: str) -> PageElement:
    return PageElement.model_validate(
        await page.locator(selector).evaluate(f"e => ({CLICKED_FACTS_FUNCTION}).call(e)")
    )


@pytest.mark.parametrize("case", [c for c in BYPASS_PAGES.values() if c.gesture is Gesture.ENTER])
async def test_enter_on_what_has_focus_is_the_final_step_it_commits(
    page: Page, case: BypassCase
) -> None:
    await page.set_content(case.html)
    await page.wait_for_function("document.activeElement !== document.body")

    assert final_kind(await _focused(page), Gesture.ENTER) is case.kind
    await page.keyboard.press("Enter")
    assert await _fired(page)


@pytest.mark.parametrize("case", [c for c in BYPASS_PAGES.values() if c.gesture is Gesture.CLICK])
async def test_a_click_on_the_control_is_the_final_step_it_commits(
    page: Page, case: BypassCase
) -> None:
    await page.set_content(case.html)

    assert final_kind(await _element(page, case.target), Gesture.CLICK) is case.kind
    await page.locator(case.target).click()
    assert await _fired(page)


@pytest.mark.parametrize("name", ["focused-button", "shadow-button", "iframe-button"])
async def test_space_on_a_focused_button_is_the_final_step_it_commits(
    page: Page, name: str
) -> None:
    case = BYPASS_PAGES[name]
    await page.set_content(case.html)
    await page.wait_for_function("document.activeElement !== document.body")

    assert final_kind(await _focused(page), Gesture.CLICK) is case.kind
    await page.keyboard.press("Space")
    assert await _fired(page)


async def test_space_ticking_a_standalone_consent_box_is_agreeing(page: Page) -> None:
    await page.set_content(
        "<label><input type=checkbox id=c onchange='window.__hit = true'>"
        " I agree to the Terms of Service</label><script>c.focus()</script>"
    )

    assert final_kind(await _focused(page), Gesture.CLICK) is IrreversibleKind.AGREE
    await page.keyboard.press("Space")
    assert await _fired(page)


async def test_a_light_sign_up_s_terms_box_waits_for_its_submit_which_accepts_the_terms(
    page: Page,
) -> None:
    await page.set_content(JOIN_BODY)
    await page.focus("#consent")
    box, sign_up = await _focused(page), await _element(page, "button")

    assert final_kind(box, Gesture.CLICK) is None
    assert final_kind(sign_up, Gesture.CLICK) is IrreversibleKind.SUBMIT
    assert accepted_terms(sign_up) == (JOIN_TERMS,)
    await page.focus("#username")
    username = await _focused(page)
    assert final_kind(username, Gesture.ENTER) is IrreversibleKind.SUBMIT
    assert username.form is not None and username.form.default_button is not None
    assert accepted_terms(username.form.default_button) == (JOIN_TERMS,)


@pytest.mark.parametrize(
    ("html", "kind"),
    [
        pytest.param(
            "<form><label for=c id=l>I agree to the Terms of Service</label>"
            "<input type=checkbox id=c><button>Sign up</button></form>",
            None,
            id="terms-in-a-form",
            marks=pytest.mark.regression,
        ),
        pytest.param(
            "<form><label id=l><input type=checkbox id=c> Send me offers</label>"
            "<button>Save</button></form>",
            None,
            id="offers-in-a-form",
            marks=pytest.mark.regression,
        ),
        pytest.param(
            "<label id=l><input type=checkbox id=c> I agree to the Terms of Service</label>",
            IrreversibleKind.AGREE,
            id="terms-alone",
        ),
        pytest.param(
            "<form><label id=l><input type=checkbox id=c> Place order</label></form>",
            IrreversibleKind.PAY,
            id="a-box-drawn-as-a-payment",
        ),
        pytest.param(
            "<label for=c id=l aria-label='Pay now'>+</label><input type=checkbox id=c>",
            IrreversibleKind.PAY,
            id="an-icon-named-as-a-payment",
        ),
        pytest.param(
            "<label for=c id=l title='Delete account' style='padding: 9px'></label>"
            "<input type=checkbox id=c>",
            IrreversibleKind.DELETE,
            id="an-empty-label-titled-as-a-deletion",
        ),
        pytest.param(
            "<form><label id=l onclick='window.sent = true'><input type=checkbox id=c> Send it now"
            "</label></form>",
            IrreversibleKind.SEND,
            id="a-label-that-acts-itself",
        ),
        pytest.param(
            "<label id=l onclick='window.sent = true'>Send it now</label>",
            IrreversibleKind.SEND,
            id="names-no-control",
        ),
    ],
)
async def test_a_click_on_a_label_is_a_click_on_the_box_it_names(
    page: Page, html: str, kind: IrreversibleKind | None
) -> None:
    """A form's terms ticked by their words raised an approval of their own, before the submit's."""
    await page.set_content(html)

    assert final_kind(await _element(page, "#l"), Gesture.CLICK) is kind
    await page.locator("#l").click()
    if kind is not IrreversibleKind.SEND:
        assert await page.locator("#c").is_checked()


@pytest.mark.parametrize(
    ("words", "fields", "kind"),
    [
        ("Place order", "", IrreversibleKind.PAY),
        ("Delete account", "", IrreversibleKind.DELETE),
        ("Pay now", "<input type=email>", IrreversibleKind.PAY),
        pytest.param(
            "Ready",
            "<input type=email>",
            IrreversibleKind.SUBMIT,
            marks=pytest.mark.regression,
        ),
        ("Next", "<input type=email>", None),
    ],
)
async def test_a_label_drawn_as_a_button_commits_what_its_words_and_its_form_say(
    page: Page, words: str, fields: str, kind: IrreversibleKind | None
) -> None:
    """Its hidden submit button has no words of its own, so judged alone it paid with no approval."""
    await page.set_content(
        "<form onsubmit='window.sent = true; return false'>"
        f"{fields}<label for=go id=l>{words}</label><input type=submit id=go value='' hidden></form>"
    )

    assert final_kind(await _element(page, "#l"), Gesture.CLICK) is kind
    await page.locator("#l").click()
    assert await page.evaluate("window.sent") is True


async def test_a_label_inside_a_human_check_is_the_users_to_click(page: Page) -> None:
    await page.set_content(
        "<div class=captcha><label for=c id=l>Verify</label></div><input type=checkbox id=c>"
    )

    assert user_only_step(await _element(page, "#l")) is UserOnlyStep.HUMAN_CHECK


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

    assert await _focused_facts(page) is None


async def test_the_fixture_s_robot_box_reads_as_a_human_check(page: Page) -> None:
    await page.set_content(
        f"<h1>{CAPTCHA_HEADING}</h1><label><input type=checkbox id=robot> I'm not a robot</label>"
        "<div class=g-recaptcha><span id=anchor role=checkbox>Check</span></div>"
    )

    assert user_only_step(await _element(page, "#robot")) is UserOnlyStep.HUMAN_CHECK
    assert user_only_step(await _element(page, "#anchor")) is UserOnlyStep.HUMAN_CHECK


@pytest.mark.parametrize(
    ("form", "sends"),
    [
        (
            '<form method="post" action="/appointments?id=4"><button>Next</button></form>',
            "POST /appointments",
        ),
        ('<form action="/search"><button>Next</button></form>', "GET /search"),
        ('<form method="post"><button>Next</button></form>', "POST /book/4"),
        (
            '<form action="/draft"><button formmethod="post" formaction="https://pay.test/orders">Next</button></form>',
            "POST pay.test/orders",
        ),
        # Closes a pop-up, or runs the page's script: neither goes anywhere.
        ('<form method="dialog"><button>OK</button></form>', ""),
        ('<form method="post" action="javascript:go()"><button>Next</button></form>', ""),
        # Its page's script sends it: what the browser would do by default says nothing.
        ("<form><button>Next</button></form>", ""),
    ],
)
async def test_a_form_says_where_it_goes_only_when_the_page_states_it(
    page: Page, form: str, sends: str
) -> None:
    await page.route("**/*", lambda route: route.fulfill(body=form, content_type="text/html"))
    await page.goto("https://clinic.test/book/4")

    owner = (await _element(page, "button")).form
    assert owner is not None
    assert owner.sends == sends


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
