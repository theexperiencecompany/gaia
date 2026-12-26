"""Whether a page tells its site it is on a phone, for as long as someone drives it from one.

Many sites send a phone another page altogether: at a phone's width alone, their desktop one
is cut off. The page in front was sent to a computer, so it is opened again as a phone's,
unless that could cost the user something they or GAIA already did on it. Given back, it is
left as it is, and what GAIA opens next is a computer's again.
"""

from __future__ import annotations

from app.browser_host.cdp_mux import CdpMux, cdp_call
from app.browser_host.cdp_shapes import BrowserVersion

_IDENTITY_METHOD = "Emulation.setUserAgentOverride"
#: Chrome on Android, in the reduced form it sends itself: the same engine, so nothing contradicts it.
_PHONE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/{major}.0.0.0 Mobile Safari/537.36"
)
_PHONE_HINTS = {
    "platform": "Android",
    "platformVersion": "16.0.0",
    "architecture": "",
    "model": "",
    "mobile": True,
}
# Not where something is filled in, nor at a one-time code, which asking again may replace.
_OPEN_AGAIN = """(() => {
  const shown = (e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const fields = [...document.querySelectorAll('input, textarea')].filter(
    (e) => shown(e) && !['submit', 'button', 'reset', 'image', 'checkbox', 'radio'].includes(e.type));
  const code = (e) => e.autocomplete === 'one-time-code' || e.maxLength === 1;
  if (!/^https?:$/.test(location.protocol) || fields.some((e) => e.value || code(e))) return false;
  // Asked for afresh, never sent again: a reload repeats a form's post.
  if (location.hash) location.reload(); else location.replace(location.href);
  return true;
})()"""


async def be_a_phone(mux: CdpMux, page_session: str) -> None:
    """Have the page say it is a phone's from now on, and open it again as one where nothing is lost by it."""
    version = BrowserVersion.model_validate(await cdp_call(mux, "Browser.getVersion"))
    major = version.product.partition("/")[2].partition(".")[0]
    await cdp_call(
        mux,
        _IDENTITY_METHOD,
        {
            "userAgent": _PHONE_USER_AGENT.format(major=major),
            "platform": "Linux armv81",
            "userAgentMetadata": _PHONE_HINTS,
        },
        session_id=page_session,
    )
    await cdp_call(mux, "Runtime.evaluate", {"expression": _OPEN_AGAIN}, session_id=page_session)


async def be_a_computer(mux: CdpMux, page_session: str) -> None:
    """Have the page say it is the browser it is again."""
    await cdp_call(mux, _IDENTITY_METHOD, {"userAgent": ""}, session_id=page_session)
