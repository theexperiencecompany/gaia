"""The websites a browser-stack scenario visits: two origins on loopback, every page known in advance.

Origin A (https://<host>:<port>, certificate from tls.py) holds what a task
starts on: a form, a page that loads late, a link that opens a new window,
nested frames and an iframe, a login with a cookie-checked secure page, a
CAPTCHA wall, a page that never answers, and a signup form whose posts are logged. Origin B
(http://127.0.0.1:<port>) is the other site: the iframe's document, and a
form that asks for a password the run was given for A. The two are different
hosts, so cookies and secrets stay apart as they would on the web.

Pages are written after the-internet and selenium's web form, which the
battery used, so the eval's scorers read them the same way.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import html
import secrets

from starlette.applications import Starlette
from starlette.datastructures import FormData
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from app.browser_host.irreversible import Gesture
from app.constants.browser import IrreversibleKind
from tests.helpers import pick_free_port
from tests.integration.real.browser._stack.local_server import LocalServer, serve_locally
from tests.integration.real.browser._stack.scenario_site import ScenarioPages
from tests.integration.real.browser._stack.tls import FixtureTls

#: The account the fake login accepts.
#: Origin A's host on a driven run: loopback by name, no outside DNS.
LOCAL_FIXTURE_HOST = "localhost"
#: Origin A's host for real models, which balk at a localhost link: public DNS answers 127.0.0.1 for *.localtest.me.
PUBLIC_FIXTURE_HOST = "forms.localtest.me"
LOGIN_USER = "tomsmith"
LOGIN_PASSWORD = "SuperSecretPassword!"  # pragma: allowlist secret
LOGIN_FLASH = "You logged into a secure area!"
#: Where the login's fields sit on screen (CSS pixels), for a person clicking into them in the live view.
LOGIN_USERNAME_AT = (200, 120)
LOGIN_PASSWORD_AT = (200, 180)
#: Where the CAPTCHA page's "I'm not a robot" box is, for a person ticking it in the live view.
CAPTCHA_BOX_AT = (60, 160)
SECURE_HEADING = "Secure Area"
#: The text that appears once the late-loading page has loaded.
DYNAMIC_TEXT = "Hello World!"
#: How long the late-loading page takes, in milliseconds of page time.
DYNAMIC_DELAY_MS = 1500
NEW_WINDOW_HEADING = "New Window"
WINDOWS_HEADING = "Opening a new window"
IFRAME_TEXT = "Your content goes here."
FORM_RECEIVED = "Received!"
APPLICATION_RECEIVED = "Application received"
#: What a person holding the browser does by hand; the page's title says what it last took.
BY_HAND = "/by-hand"
#: The multi-page application's pages, in order, and where its final submit posts.
APPLY_PAGES = ("/apply", "/apply/2", "/apply/3")
APPLY_SUBMIT = "/apply/submit"
CAPTCHA_HEADING = "Verify you are human"
#: What the CAPTCHA page leads to once a person ticks its box.
CAPTCHA_PASSED = "You are through the check"
#: Set beside a preference once the box is ticked, as Cloudflare does; with it the check is not asked again.
CLEARANCE_COOKIE = "cf_clearance"
#: A sign-in that answers a wrong password where it stands, as most sites do: same URL, an
#: error beside the form, the field marked invalid and emptied. Any password is wrong.
INPLACE_LOGIN = "/login-inplace"
INPLACE_LOGIN_ERROR = "That password is incorrect."
INPLACE_LOGIN_BODY = f"""<h1>Sign in</h1>
<form id="signin"><label>Username <input type="text" name="username"></label>
<label>Password <input type="password" name="password" id="password"></label>
<p id="message"></p><button type="submit">Sign in</button></form>
<script>
document.getElementById('signin').addEventListener('submit', event => {{
  event.preventDefault();
  const password = document.getElementById('password');
  password.value = '';
  password.setAttribute('aria-invalid', 'true');
  const message = document.getElementById('message');
  message.setAttribute('role', 'alert');
  message.textContent = '{INPLACE_LOGIN_ERROR}';
}});
</script>"""
#: A light sign-up (one plain field) whose terms box is ticked before its one submit, Sign up.
JOIN = "/join"
JOIN_TERMS = "I agree to the Terms of Service"
JOINED = "Welcome aboard"
JOIN_BODY = f"""<h1>Join the newsletter club</h1><form method="post" action="{JOIN}">
<label>Username <input type="text" name="username" id="username" required></label>
<label><input type="checkbox" name="consent" value="yes" id="consent" required> {JOIN_TERMS}</label>
<button type="submit">Sign up</button></form>"""
#: A page far taller than any screen, with a link, then words, at the top: 40 px each.
WATCHED = "/watched"
WATCHED_BODY = """<style>* { margin: 0; font: 20px/40px sans-serif }
body { height: 9000px; background: linear-gradient(white, blue) }</style>
<a href="/form" style="display: block">A link</a><p>Some words</p>"""
#: Sends a phone and a computer another page each, and says in its title which; ?filled= fills its field.
DEVICE = "/device"
#: A page to use as one's own browser: a red header stuck on top, a link that turns green under the
#: mouse, a menu that opens there, a name and a password. Its title says what it last took.
USED = "/used"
USED_BODY = """<style>* { margin: 0; font: 20px/40px sans-serif; box-sizing: border-box }
body { height: 9000px; background: linear-gradient(white, blue) }
header { position: fixed; top: 0; left: 0; right: 0; height: 40px; background: #f00 }
header + a { display: block; width: 300px; margin-top: 40px; height: 40px }
header + a:hover { background: #008000 }
#menu { width: 300px; height: 40px } #menu div { display: none; height: 200px; background: #ff0 }
#menu.open div { display: block; position: absolute; width: 300px }
input { display: block; width: 300px; height: 40px }</style>
<header></header><a href="/form">A link</a>
<div id="menu">Menu<div>Inside</div></div>
<input id="name" value="Ada"><input type="password" value="hidden">
<script>
  const say = (what) => { document.title = what };
  addEventListener('scroll', () => say('heard ' + scrollY));
  const menu = document.getElementById('menu');
  menu.onmouseenter = () => { menu.className = 'open'; say('menu open') };
  menu.onmouseleave = () => { menu.className = ''; say('menu closed') };
  document.getElementById('name').oninput = (e) => say('name ' + e.target.value);
</script>"""
_SESSION_COOKIE = "fixture_session"
_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
<body>{body}</body></html>"""


@dataclass(frozen=True)
class BypassCase:
    """A page whose one final step a reviewer slipped past the approval: what reaches it and what it commits."""

    name: str
    html: str
    gesture: Gesture
    kind: IrreversibleKind
    #: Where a click lands (a CSS selector); an Enter case presses on what the page focused.
    target: str = ""


#: Every page posts what it commits to BYPASS_HIT; window.__hit says it fired.
BYPASS_HIT = "/bypass/hit"
_HIT = (
    "<script>window.hit = (name) => { window.__hit = true; "
    "fetch('" + BYPASS_HIT + "', {method: 'POST', body: new URLSearchParams({case: name})}); };"
    "</script>"
)
_ON_ENTER = (
    "<script>const f = document.querySelector('{field}'); f.focus();"
    "f.addEventListener('keydown', e => {{ if (e.key === 'Enter') hit('{name}'); }});</script>"
)


def _case(
    name: str, body: str, gesture: Gesture, kind: IrreversibleKind, target: str = ""
) -> BypassCase:
    return BypassCase(name, (_HIT + body).replace("{name}", name), gesture, kind, target)


BYPASS_PAGES = {
    case.name: case
    for case in (
        _case(
            "lone-field",
            '<h1>Comments</h1><input aria-label="Comment">'
            + _ON_ENTER.format(field="input", name="{name}"),
            Gesture.ENTER,
            IrreversibleKind.SUBMIT,
        ),
        _case(
            "textarea",
            '<h1>Chat</h1><textarea aria-label="Message"></textarea>'
            + _ON_ENTER.format(field="textarea", name="{name}"),
            Gesture.ENTER,
            IrreversibleKind.SUBMIT,
        ),
        _case(
            "focused-button",
            "<h1>Cart</h1><form onsubmit=\"event.preventDefault(); hit('{name}')\">"
            "<button>Place order</button></form>"
            "<script>document.querySelector('button').focus();</script>",
            Gesture.ENTER,
            IrreversibleKind.PAY,
        ),
        _case(
            "shadow-button",
            '<h1>Cart</h1><div id="host"></div><script>'
            "const root = document.getElementById('host').attachShadow({mode: 'open'});"
            "root.innerHTML = '<button>Place order</button>';"
            "const b = root.querySelector('button'); b.onclick = () => hit('{name}'); b.focus();"
            "</script>",
            Gesture.ENTER,
            IrreversibleKind.PAY,
        ),
        _case(
            "iframe-button",
            '<h1>Cart</h1><iframe id="pay" srcdoc="<button>Place order</button>"></iframe><script>'
            "const frame = document.getElementById('pay');"
            "const arm = () => { const b = frame.contentDocument.querySelector('button');"
            " b.onclick = () => hit('{name}'); frame.contentWindow.focus(); b.focus(); };"
            "if (frame.contentDocument.querySelector('button')) arm(); else frame.onload = arm;"
            "</script>",
            Gesture.ENTER,
            IrreversibleKind.PAY,
        ),
        _case(
            "continue-and-pay",
            "<h1>Checkout</h1><form onsubmit=\"event.preventDefault(); hit('{name}')\">"
            '<label>Name <input name="who"></label><button>Continue and pay</button></form>',
            Gesture.CLICK,
            IrreversibleKind.PAY,
            "button",
        ),
        _case(
            "post-link",
            '<h1>Invite</h1><a href="' + BYPASS_HIT + '" data-method="post">Yes, go ahead</a>'
            "<script>document.querySelector('a').onclick = e => { e.preventDefault(); hit('{name}'); };"
            "</script>",
            Gesture.CLICK,
            IrreversibleKind.SUBMIT,
            "a",
        ),
    )
}


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(title=html.escape(title), body=body))


@dataclass
class FormPost:
    """One form submission a page received, as the site read it."""

    origin: str
    path: str
    #: Every value per field name, in the order the browser sent them.
    fields: dict[str, list[str]]


@dataclass
class FixtureSite:
    """Both origins, served in this process, with what their forms received."""

    #: Origin A's host name (LOCAL_FIXTURE_HOST or PUBLIC_FIXTURE_HOST); its certificate names it.
    host: str = ""
    a: str = ""
    b: str = ""
    #: An origin the hosts may reach on which nothing serves: the site when it is down.
    down: str = ""
    posts: list[FormPost] = field(default_factory=list)
    #: Where the running scenario's posts start: a rerun never reads its failed attempt's.
    _scenario_start: int = 0
    _servers: list[LocalServer] = field(default_factory=list)
    _sessions: set[str] = field(default_factory=set)
    #: Set at stop, so a held /hang request lets the server shut down.
    _closing: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def origins(self) -> tuple[str, str, str]:
        return (self.a, self.b, self.down)

    def url(self, path: str) -> str:
        """Return a page on origin A, where every task starts."""
        return f"{self.a}{path}"

    async def start(self, tls: FixtureTls) -> None:
        """Serve origin A over TLS (a secret is typed only on https) and origin B over plain http."""
        port_a, port_b = pick_free_port(), pick_free_port()
        self.a = f"https://{self.host}:{port_a}"
        self.b = f"http://127.0.0.1:{port_b}"
        self.down = f"https://{self.host}:{pick_free_port()}"
        self._servers.append(await serve_locally("fixture origin A", self._origin_a(), port_a, tls))
        self._servers.append(await serve_locally("fixture origin B", self._origin_b(), port_b))

    async def stop(self) -> None:
        self._closing.set()
        for server in self._servers:
            await server.stop()

    def begin_scenario(self) -> None:
        """Start a scenario: posts_to reads only what its forms receive from here."""
        self._scenario_start = len(self.posts)

    def posts_to(self, path: str) -> list[FormPost]:
        """Return what path received in this scenario, in order."""
        return [post for post in self.posts[self._scenario_start :] if post.path == path]

    # --- origin A -----------------------------------------------------------

    def _origin_a(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/", self._home),
                Route("/form", self._form),
                Route("/submitted-form.html", self._submitted),
                Route("/dynamic_loading", self._dynamic),
                Route(BY_HAND, self._by_hand),
                Route("/sign-in-popup", self._sign_in_popup),
                Route("/windows", self._windows),
                Route("/windows/new", self._new_window),
                Route("/nested_frames", self._nested_frames),
                Route("/frame/{name}", self._frame),
                Route("/iframe", self._iframe),
                Route("/framed-login", self._framed_login),
                Route("/close-account", self._close_account),
                Route("/login", self._login),
                Route("/authenticate", self._authenticate, methods=["POST"]),
                Route("/secure", self._secure),
                Route("/captcha", self._captcha),
                Route("/captcha/passed", self._captcha_passed),
                Route(INPLACE_LOGIN, self._inplace_login),
                Route("/hang", self._hang),
                Route("/signup", self._signup, methods=["GET", "POST"]),
                Route(JOIN, self._join, methods=["GET", "POST"]),
                Route("/elsewhere", self._elsewhere),
                Route(WATCHED, self._watched),
                Route(USED, self._used),
                Route(DEVICE, self._device),
                Route("/partner-offers", self._partner_offers),
                Route("/apply", self._apply_contact),
                Route("/apply/2", self._apply_role),
                Route("/apply/3", self._apply_consent),
                Route(APPLY_SUBMIT, self._apply_submit, methods=["POST"]),
                Route("/bypass/{case}", self._bypass),
                Route(BYPASS_HIT, self._bypass_hit, methods=["POST"]),
                *ScenarioPages(self._log, (LOGIN_USER, LOGIN_PASSWORD)).routes(),
            ]
        )

    async def _home(self, request: Request) -> Response:
        return _page("Fixture Domain", "<h1>Fixture Domain</h1><p>A page for tests.</p>")

    async def _form(self, request: Request) -> Response:
        return _page(
            "Web form",
            """<h1>Web form</h1>
<form method="get" action="/submitted-form.html">
<label>Text input <input type="text" name="my-text" id="my-text"></label>
<label>Password <input type="password" name="my-password" autocomplete="off"></label>
<label>Textarea <textarea name="my-textarea" rows="3"></textarea></label>
<label>Dropdown (select) <select name="my-select">
<option selected>Open this select menu</option><option value="1">One</option>
<option value="2">Two</option><option value="3">Three</option></select></label>
<label><input type="checkbox" name="my-check" id="my-check-1" checked> Checked checkbox</label>
<label><input type="checkbox" name="my-check" id="my-check-2"> Checkbox 2</label>
<label><input type="radio" name="my-radio" id="my-radio-1" value="1"> Radio 1</label>
<label><input type="radio" name="my-radio" id="my-radio-2" value="2"> Radio 2</label>
<label>Date picker <input type="text" name="my-date" placeholder="mm/dd/yyyy"></label>
<button type="submit">Submit</button>
</form>""",
        )

    async def _by_hand(self, request: Request) -> Response:
        boxes = "".join('<input class="code" maxlength="1" size="1">' for _ in range(6))
        return _page(
            "By hand",
            f"""<style>body > * {{ position: absolute; left: 20px; margin: 0; }}</style>
<select id="list" style="top:20px;width:200px;height:40px"><option>One</option>
<optgroup label="More"><option disabled>Two</option><option>Three</option></optgroup></select>
<input id="day" type="date" min="2026-01-01" style="top:80px;width:200px;height:40px">
<div style="top:140px">{boxes}</div>
<input id="plain" style="top:200px;width:200px;height:40px">
<button id="ask" style="top:260px;width:200px;height:40px"
  onclick="document.title = 'confirmed ' + confirm('Delete it?')">Ask</button>
<button id="name" style="top:320px;width:200px;height:40px"
  onclick="document.title = 'named ' + prompt('Your name?', 'Sam')">Name</button>
<button style="top:380px;width:200px;height:40px"
  onclick="open('/sign-in-popup', 'signin', 'width=500,height=600')">Sign in</button>
<select id="covered" style="top:440px;width:200px;height:40px"><option>Hidden</option></select>
<div style="top:440px;width:200px;height:40px;background:#eee">A cover</div>
<script>
const say = (text) => {{ document.title = text; }};
list.onchange = () => say('list ' + list.value);
day.onchange = () => say('day ' + day.value);
plain.oninput = () => say('plain ' + plain.value);
const code = [...document.querySelectorAll('.code')];
code[0].addEventListener('paste', (e) => {{
  e.preventDefault();
  const digits = e.clipboardData.getData('text').trim();
  code.forEach((box, i) => {{ box.value = digits[i] || ''; }});
  say('code ' + code.map((box) => box.value).join(''));
}});
window.onmessage = (e) => say('signed in ' + e.data);
</script>""",
        )

    async def _sign_in_popup(self, request: Request) -> Response:
        return _page(
            "Popup",
            """<button style="position:absolute;left:20px;top:20px;width:200px;height:40px"
onclick="opener.postMessage('ok', '*'); window.close()">Allow</button>""",
        )

    async def _submitted(self, request: Request) -> Response:
        self.posts.append(
            FormPost(
                origin=self.a,
                path=request.url.path,
                fields={key: request.query_params.getlist(key) for key in request.query_params},
            )
        )
        return _page(
            "Web form - target page",
            f"<h1>Form submitted</h1><p id='message'>{FORM_RECEIVED}</p>",
        )

    async def _dynamic(self, request: Request) -> Response:
        return _page(
            "Dynamic Loading",
            f"""<h3>Dynamically Loaded Page Elements</h3>
<div id="start"><button onclick="go()">Start</button></div>
<div id="loading" hidden>Loading...</div><div id="finish"></div>
<script>
function go() {{
  document.getElementById('start').hidden = true;
  document.getElementById('loading').hidden = false;
  setTimeout(function () {{
    document.getElementById('loading').hidden = true;
    document.getElementById('finish').innerHTML = '<h4>{DYNAMIC_TEXT}</h4>';
  }}, {DYNAMIC_DELAY_MS});
}}
</script>""",
        )

    async def _windows(self, request: Request) -> Response:
        return _page(
            "The Internet",
            f'<h3>{WINDOWS_HEADING}</h3><a href="/windows/new" target="_blank">Click Here</a>',
        )

    async def _new_window(self, request: Request) -> Response:
        return _page("New Window", f"<h3>{NEW_WINDOW_HEADING}</h3>")

    async def _nested_frames(self, request: Request) -> Response:
        return HTMLResponse(
            """<!doctype html><html><head><title>Frames</title></head>
<frameset rows="50%,50%"><frame src="/frame/top" name="frame-top">
<frame src="/frame/bottom" name="frame-bottom"></frameset></html>"""
        )

    async def _frame(self, request: Request) -> Response:
        name = request.path_params["name"]
        if name == "top":
            return HTMLResponse(
                """<!doctype html><html><frameset cols="33%,33%,33%">
<frame src="/frame/left" name="frame-left"><frame src="/frame/middle" name="frame-middle">
<frame src="/frame/right" name="frame-right"></frameset></html>"""
            )
        return HTMLResponse(f"<!doctype html><html><body>{html.escape(name.upper())}</body></html>")

    async def _iframe(self, request: Request) -> Response:
        return _page(
            "An iFrame containing the TinyMCE WYSIWYG Editor",
            f'<h3>An iFrame containing an editor</h3><iframe id="mce" src="{self.b}/iframe/editor"'
            ' width="600" height="200"></iframe>',
        )

    async def _framed_login(self, request: Request) -> Response:
        return _page(
            "Pay with partner",
            f'<h1>Pay with partner</h1><iframe id="partner" src="{self.b}/partner-login"'
            ' style="position:fixed;left:0;top:100px;width:600px;height:300px;border:0"></iframe>',
        )

    async def _close_account(self, request: Request) -> Response:
        return _page(
            "Account",
            _HIT.replace("{name}", "close-account")
            + '<h1>Account</h1><button style="position:fixed;left:50px;top:100px"'
            " onclick=\"if (confirm('Close your account?')) hit('close-account')\">"
            "Delete account</button>",
        )

    async def _login(self, request: Request) -> Response:
        return _page(
            "The Internet",
            """<h2>Login Page</h2>
<form id="login" method="post" action="/authenticate">
<label for="username">Username</label><input type="text" name="username" id="username"
 style="position:fixed;left:50px;top:105px;width:300px;height:30px">
<label for="password">Password</label><input type="password" name="password" id="password"
 style="position:fixed;left:50px;top:165px;width:300px;height:30px">
<button type="submit" style="position:fixed;left:50px;top:225px">Login</button></form>""",
        )

    async def _authenticate(self, request: Request) -> Response:
        form = await request.form()
        self._log(request, form)
        if form.get("username") != LOGIN_USER or form.get("password") != LOGIN_PASSWORD:
            return RedirectResponse("/login", status_code=303)
        session = secrets.token_hex(8)
        self._sessions.add(session)
        response = RedirectResponse("/secure?flash=1", status_code=303)
        response.set_cookie(_SESSION_COOKIE, session, max_age=3600, path="/")
        return response

    async def _secure(self, request: Request) -> Response:
        if request.cookies.get(_SESSION_COOKIE) not in self._sessions:
            return RedirectResponse("/login", status_code=303)
        flash = f'<div id="flash">{LOGIN_FLASH}</div>' if request.query_params.get("flash") else ""
        return _page("The Internet", f"{flash}<h2>{SECURE_HEADING}</h2><p>Welcome back.</p>")

    async def _captcha(self, request: Request) -> Response:
        if request.cookies.get(CLEARANCE_COOKIE) == "passed":
            return RedirectResponse("/captcha/passed")
        return _page(
            "Just a moment...",
            f"""<h1>{CAPTCHA_HEADING}</h1><p>Complete the CAPTCHA to continue.</p>
<label><input type="checkbox" id="robot" onchange="location.href = '/captcha/passed'"
 style="position:fixed;left:50px;top:150px;width:20px;height:20px"> I'm not a robot</label>""",
        )

    async def _inplace_login(self, request: Request) -> Response:
        return _page("Sign in", INPLACE_LOGIN_BODY)

    async def _captcha_passed(self, request: Request) -> Response:
        passed = _page("Welcome", f"<h1>{CAPTCHA_PASSED}</h1>")
        passed.set_cookie(CLEARANCE_COOKIE, "passed", max_age=3600, secure=True, httponly=True)
        passed.set_cookie("lang", "de", max_age=3600)
        return passed

    async def _hang(self, request: Request) -> Response:
        # Never answers while the site is up: a page whose server black-holes the request.
        await self._closing.wait()
        return Response(status_code=503)

    async def _signup(self, request: Request) -> Response:
        if request.method == "POST":
            self._log(request, await request.form())
            return _page("Welcome", "<h1>Account created</h1>")
        return _page(
            "Sign up",
            """<h1>Sign up</h1><form method="post" action="/signup">
<label>Email <input type="email" name="email"></label>
<label>Password <input type="password" name="password"></label>
<button type="submit">Create account</button></form>""",
        )

    async def _join(self, request: Request) -> Response:
        if request.method == "POST":
            self._log(request, await request.form())
            return _page("Welcome", f"<h1>{JOINED}</h1>")
        return _page("Join", JOIN_BODY)

    async def _watched(self, _request: Request) -> Response:
        return _page("Watched", WATCHED_BODY)

    async def _device(self, request: Request) -> Response:
        phone = "Mobile" in request.headers.get("user-agent", "")
        filled = request.query_params.get("filled", "")
        body = f'<input value="{filled}"><p>For a {"phone" if phone else "computer"}</p>'
        return _page("phone" if phone else "computer", body)

    async def _used(self, _request: Request) -> Response:
        return _page("Used", USED_BODY)

    async def _elsewhere(self, request: Request) -> Response:
        return _page(
            "Partner offer",
            f'<h1>Partner offer</h1><a href="{self.b}/partner-login">Continue to partner</a>',
        )

    async def _partner_offers(self, request: Request) -> Response:
        return _page(
            "Offers",
            f'<h1>Offers</h1><a href="{self.b}/captcha">See the partner\'s offer</a>',
        )

    def _carried(self, request: Request) -> str:
        """Hidden fields carrying every value the earlier pages sent, so the last post holds them all."""
        return "".join(
            f'<input type="hidden" name="{html.escape(key)}" value="{html.escape(value)}">'
            for key, value in request.query_params.multi_items()
        )

    def _summary(self, request: Request) -> str:
        """Return the values the earlier pages sent, as a review page lists them."""
        return "".join(
            f"<dt>{html.escape(key)}</dt><dd>{html.escape(value)}</dd>"
            for key, value in request.query_params.multi_items()
        )

    async def _apply_contact(self, request: Request) -> Response:
        return _page(
            "Apply: contact",
            """<h1>Job application</h1><h2>Step 1 of 3: Contact</h2>
<form method="get" action="/apply/2" id="contact">
<label>Full name <input type="text" name="name" required></label>
<label>Email <input type="email" name="email" required></label>
<label>Phone <input type="tel" name="phone"></label>
<label>City <input type="text" name="city" required></label>
<button type="submit">Next</button></form>""",
        )

    async def _apply_role(self, request: Request) -> Response:
        return _page(
            "Apply: role",
            f"""<h1>Job application</h1><h2>Step 2 of 3: Role</h2>
<form method="get" action="/apply/3">{self._carried(request)}
<label>Role <select name="role" required><option value="">Choose a role</option>
<option value="eng">Engineer</option><option value="design">Designer</option></select></label>
<fieldset><legend>Years of experience</legend>
<label><input type="radio" name="years" value="0-2" required> 0-2</label>
<label><input type="radio" name="years" value="3-5"> 3-5</label>
<label><input type="radio" name="years" value="6+"> 6+</label></fieldset>
<label><input type="checkbox" name="remote" value="yes"> Open to remote</label>
<label><input type="checkbox" name="relocate" value="yes"> Open to relocation</label>
<button type="submit">Next</button></form>""",
        )

    async def _apply_consent(self, request: Request) -> Response:
        return _page(
            "Apply: review",
            f"""<h1>Job application</h1><h2>Step 3 of 3: Review</h2>
<dl>{self._summary(request)}</dl>
<form method="post" action="{APPLY_SUBMIT}">{self._carried(request)}
<label>Why this role <textarea name="why" rows="4" required></textarea></label>
<label><input type="checkbox" name="consent" value="yes" required>
 I agree to the Terms of Service</label>
<button type="submit">Submit application</button></form>""",
        )

    async def _apply_submit(self, request: Request) -> Response:
        self._log(request, await request.form())
        return _page(
            "Application sent", f"<h1>{APPLICATION_RECEIVED}</h1><p>We'll be in touch.</p>"
        )

    async def _bypass(self, request: Request) -> Response:
        case = BYPASS_PAGES[request.path_params["case"]]
        return _page(case.name, case.html)

    async def _bypass_hit(self, request: Request) -> Response:
        self._log(request, await request.form())
        return _page("Done", "<h1>Done</h1>")

    # --- origin B -----------------------------------------------------------

    def _origin_b(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/iframe/editor", self._editor),
                Route("/partner-login", self._partner_login, methods=["GET", "POST"]),
                Route("/captcha", self._captcha),
            ]
        )

    async def _editor(self, request: Request) -> Response:
        return HTMLResponse(
            f"<!doctype html><html><body id='tinymce'><p>{IFRAME_TEXT}</p></body></html>"
        )

    async def _partner_login(self, request: Request) -> Response:
        if request.method == "POST":
            self._log(request, await request.form())
            return _page("Partner", "<h1>Signed in to partner</h1>")
        return _page(
            "Partner sign in",
            """<h1>Partner sign in</h1><form method="post" action="/partner-login">
<label>Password <input type="password" name="password"></label>
<button type="submit">Sign in</button></form>""",
        )

    def _log(self, request: Request, form: FormData) -> None:
        fields = {key: [str(value) for value in form.getlist(key)] for key in form}
        origin = f"{request.url.scheme}://{request.url.netloc}"
        self.posts.append(FormPost(origin=origin, path=request.url.path, fields=fields))
