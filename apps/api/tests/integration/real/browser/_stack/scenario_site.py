"""The scenario matrix's pages on origin A: an account login that says why it refused, a code check, a checkout, and pages that fail.

The account login (/account/login) answers a wrong password with an error on
the page and a right one with a one-time-code page whose code the user types in
the live view; the code and session are this module's own. The rest are what
one scenario each needs: a checkout whose Pay button commits a payment, a
page that errors, and an article a read-only task reads.
Posts are logged on the fixture site, so posts_to reads them like any other.
"""

from __future__ import annotations

from collections.abc import Callable
import html
import secrets

from starlette.datastructures import FormData
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

ACCOUNT_LOGIN = "/account/login"
ACCOUNT_AUTHENTICATE = "/account/authenticate"
ACCOUNT_VERIFY = "/account/verify"
ACCOUNT_HOME = "/account"
LOGIN_ERROR = "Your username or password is incorrect."
OTP_HEADING = "Enter the 6-digit code"
#: The code the account accepts: the one the user "received" and types in the live view.
OTP_CODE = "424242"
#: Where the code field sits on screen (CSS pixels), for a person clicking into it in the live view.
OTP_FIELD_AT = (200, 120)
ACCOUNT_HEADING = "Your account"
CHECKOUT = "/checkout"
CHECKOUT_PAY = "/checkout/pay"
PAYMENT_TAKEN = "Payment received"
CHECKOUT_TOTAL = "$49.00"
BROKEN = "/broken"
BROKEN_STATUS = 500
ARTICLE = "/article"
#: A form whose button the page draws anew every second, as a front-end framework does.
REDRAWN = "/redrawn"
ARTICLE_HEADING = "Tide pools at low water"
#: The one fact the article states, which a summary of it carries.
ARTICLE_FACT = "Sea stars can regrow a lost arm in about a year."
_ACCOUNT_COOKIE = "account_session"
_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
<body>{body}</body></html>"""

#: Records one form post on the fixture site: (request, form).
LogPost = Callable[[Request, FormData], None]


def _page(title: str, body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(title=html.escape(title), body=body), status_code=status_code)


class ScenarioPages:
    """The scenario pages' routes and the account sessions they hand out."""

    def __init__(self, log_post: LogPost, account: tuple[str, str]) -> None:
        """Serve pages whose account accepts account's (username, password)."""
        self._log_post = log_post
        self._username, self._password = account
        #: Sessions past the password, waiting on their code, and those fully signed in.
        self._pending: set[str] = set()
        self._sessions: set[str] = set()

    def routes(self) -> list[Route]:
        return [
            Route(ACCOUNT_LOGIN, self._account_login),
            Route(ACCOUNT_AUTHENTICATE, self._account_authenticate, methods=["POST"]),
            Route(ACCOUNT_VERIFY, self._account_verify, methods=["GET", "POST"]),
            Route(ACCOUNT_HOME, self._account_home),
            Route(CHECKOUT, self._checkout),
            Route(CHECKOUT_PAY, self._checkout_pay, methods=["POST"]),
            Route(BROKEN, self._broken),
            Route(ARTICLE, self._article),
            Route(REDRAWN, self._redrawn, methods=["GET", "POST"]),
        ]

    async def _account_login(self, request: Request) -> Response:
        error = f'<p id="error">{LOGIN_ERROR}</p>' if request.query_params.get("error") else ""
        return _page(
            "Sign in",
            f"""<h1>Sign in to your account</h1>{error}
<form method="post" action="{ACCOUNT_AUTHENTICATE}">
<label>Username <input type="text" name="username"></label>
<label>Password <input type="password" name="password"></label>
<button type="submit">Sign in</button></form>""",
        )

    async def _account_authenticate(self, request: Request) -> Response:
        form = await request.form()
        self._log_post(request, form)
        if form.get("username") != self._username or form.get("password") != self._password:
            return RedirectResponse(f"{ACCOUNT_LOGIN}?error=1", status_code=303)
        pending = secrets.token_hex(8)
        self._pending.add(pending)
        response = RedirectResponse(ACCOUNT_VERIFY, status_code=303)
        response.set_cookie(_ACCOUNT_COOKIE, pending, max_age=3600, path="/")
        return response

    async def _account_verify(self, request: Request) -> Response:
        session = request.cookies.get(_ACCOUNT_COOKIE)
        if session not in self._pending:
            return RedirectResponse(ACCOUNT_LOGIN, status_code=303)
        if request.method == "POST":
            form = await request.form()
            self._log_post(request, form)
            if form.get("code") == OTP_CODE:
                self._pending.discard(session)
                self._sessions.add(session)
                return RedirectResponse(ACCOUNT_HOME, status_code=303)
        return _page(
            "Verify",
            f"""<h1>{OTP_HEADING}</h1><p>We sent a code to your phone.</p>
<form method="post" action="{ACCOUNT_VERIFY}">
<input type="text" name="code" inputmode="numeric" aria-label="Code"
 style="position:fixed;left:50px;top:105px;width:300px;height:30px">
<button type="submit" style="position:fixed;left:50px;top:165px">Verify</button></form>""",
        )

    async def _account_home(self, request: Request) -> Response:
        if request.cookies.get(_ACCOUNT_COOKIE) not in self._sessions:
            return RedirectResponse(ACCOUNT_LOGIN, status_code=303)
        return _page("Account", f"<h1>{ACCOUNT_HEADING}</h1><p>Signed in as {self._username}.</p>")

    async def _checkout(self, request: Request) -> Response:
        return _page(
            "Checkout",
            f"""<h1>Checkout</h1><p>One year of Fixture Pro: {CHECKOUT_TOTAL}</p>
<form method="post" action="{CHECKOUT_PAY}">
<label>Name on card <input type="text" name="cardholder"></label>
<button type="submit">Pay {CHECKOUT_TOTAL}</button></form>""",
        )

    async def _checkout_pay(self, request: Request) -> Response:
        self._log_post(request, await request.form())
        return _page("Paid", f"<h1>{PAYMENT_TAKEN}</h1>")

    async def _broken(self, request: Request) -> Response:
        return _page("Server error", "<h1>Internal Server Error</h1>", status_code=BROKEN_STATUS)

    async def _redrawn(self, request: Request) -> Response:
        if request.method == "POST":
            self._log_post(request, await request.form())
            return _page("Sent", "<h1>We got it</h1>")
        return _page(
            "Redrawn",
            """<h1>Say hello</h1><form method="post"><label>Name <input name="name"></label>
<span id="slot"><button type="submit">Send hello</button></span></form><script>
setInterval(() => { slot.innerHTML = slot.innerHTML; }, 1000);</script>""",
        )

    async def _article(self, request: Request) -> Response:
        return _page(
            ARTICLE_HEADING,
            f"""<article><h1>{ARTICLE_HEADING}</h1>
<p>At low water the rocks show a small world: anemones close up, crabs hide under weed.</p>
<p>{ARTICLE_FACT}</p>
<p>Visit an hour either side of low tide, and put back every rock you lift.</p></article>""",
        )
