"""The host's own reads of the page the user sees: its filled-in fields, putting them back, its step photo.

These run on the host's trusted connection, never through the CDP gate: the API reads
fields to keep them across a pause and photographs the page for the chat's step cards.
"""

from __future__ import annotations

import base64

from pydantic import TypeAdapter

from app.browser_host.cdp_mux import cdp_call
from app.browser_host.cdp_policy import SCREENSHOT_METHOD
from app.browser_host.cdp_shapes import Evaluation, LayoutMetrics, Screenshot
from app.browser_host.focused_page import focused_page
from app.browser_host.host import BrowserHost, HostSession, StepPhoto
from app.browser_host.wire import FieldValue, PageLoad
from app.constants.browser import BROWSER_SHOT_QUALITY, BROWSER_SHOT_WIDTH

_READ_TIMEOUT_SECONDS = 10.0
#: The value a read shows for a password field that holds one; it is never read back.
PASSWORD_SET = "(set)"  # nosec B105 -- the stand-in a read shows, not a credential
# Every visible, enabled form control, each labelled as a person reads it.
_CONTROLS = """const shown = el => { const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const label = el => ((el.labels && el.labels[0] && el.labels[0].innerText) ||
    el.getAttribute('aria-label') || el.placeholder || el.name || el.id || el.tagName).trim();
  const controls = () => [...document.querySelectorAll('input, select, textarea')]
    .filter(el => el.type !== 'hidden' && !el.disabled && shown(el));"""
_FIELD_VALUES_SCRIPT = f"""(() => {{
  {_CONTROLS}
  return controls()
    .map(el => {{
      const tick = el.type === 'checkbox' || el.type === 'radio';
      const value = tick ? (el.checked ? 'ticked' : '') :
        el.tagName === 'SELECT' ? (el.selectedOptions[0] ? el.selectedOptions[0].text : '') :
        (el.type === 'password' && el.value ? '{PASSWORD_SET}' : el.value);
      return {{label: label(el), value: String(value || '')}};
    }})
    .filter(field => field.value);
}})()"""
# Put values back into the controls labelled the same, as typing would; a password is skipped.
_RESTORE_FIELDS_FUNCTION = f"""(fields) => {{
  {_CONTROLS}
  const free = controls();
  let restored = 0;
  for (const field of fields) {{
    const at = free.findIndex(el => label(el) === field.label);
    if (at < 0 || field.value === '{PASSWORD_SET}') continue;
    const [el] = free.splice(at, 1);
    if (el.type === 'checkbox' || el.type === 'radio') {{
      if (!el.checked) el.click();
    }} else if (el.tagName === 'SELECT') {{
      const option = [...el.options].find(o => o.text === field.value);
      if (!option) continue;
      el.value = option.value;
    }} else {{
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement;
      Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(el, field.value);
    }}
    el.dispatchEvent(new Event('input', {{bubbles: true}}));
    el.dispatchEvent(new Event('change', {{bubbles: true}}));
    restored += 1;
  }}
  return restored;
}}"""
_LOAD_SCRIPT = """(() => {
  const code = document.querySelector('.error-code, #error-code');
  const load = performance.getEntriesByType('navigation')[0];
  return {
    url: document.URL,
    error_code: code ? (code.innerText || code.textContent || '').trim() : '',
    status: (load && load.responseStatus) || 0,
  };
})()"""
_FIELD_VALUES: TypeAdapter[list[FieldValue]] = TypeAdapter(list[FieldValue])
_RESTORED: TypeAdapter[int] = TypeAdapter(int)


class PageScriptError(RuntimeError):
    """Raised when a host read's script throws on the page."""


async def _evaluate(session: HostSession, page_session: str, expression: str) -> object:
    reply = await cdp_call(
        session.mux,
        "Runtime.evaluate",
        {"expression": expression, "returnByValue": True},
        session_id=page_session,
        timeout=_READ_TIMEOUT_SECONDS,
    )
    evaluation = Evaluation.model_validate(reply)
    if evaluation.exception_details is not None:
        raise PageScriptError(evaluation.exception_details.text)
    return evaluation.result.value


async def read_fields(host: BrowserHost, session: HostSession) -> list[FieldValue]:
    """Read what the focused page's visible controls hold."""
    async with focused_page(host, session, timeout=_READ_TIMEOUT_SECONDS) as page_session:
        return _FIELD_VALUES.validate_python(
            await _evaluate(session, page_session, _FIELD_VALUES_SCRIPT)
        )


async def restore_fields(host: BrowserHost, session: HostSession, fields: list[FieldValue]) -> int:
    """Put recorded values back on the focused page by their labels; return how many landed."""
    call = f"({_RESTORE_FIELDS_FUNCTION})({_FIELD_VALUES.dump_json(fields).decode()})"
    async with focused_page(host, session, timeout=_READ_TIMEOUT_SECONDS) as page_session:
        return _RESTORED.validate_python(await _evaluate(session, page_session, call))


async def read_load(host: BrowserHost, session: HostSession) -> PageLoad:
    """Read how the focused page's last load went: its URL, the browser's error code, its HTTP status."""
    async with focused_page(host, session, timeout=_READ_TIMEOUT_SECONDS) as page_session:
        return PageLoad.model_validate(await _evaluate(session, page_session, _LOAD_SCRIPT))


async def photograph(host: BrowserHost, session: HostSession) -> bytes:
    """Return the focused page's visible area at the step-photo width, as JPEG.

    The session's own page is not woken for another when nothing has happened to it since its last;
    what another tab loads is not tracked, so that one is always photographed.
    """
    sleeper = session.sleeper
    if sleeper is None or session.focused_target_id != session.target_id:
        return await _capture(host, session)
    last, happened = session.photo, sleeper.last_happened
    if last is not None and sleeper.asleep and last.happened == happened:
        return last.jpeg
    jpeg = await _capture(host, session)
    session.photo = StepPhoto(happened=happened, jpeg=jpeg)
    return jpeg


async def _capture(host: BrowserHost, session: HostSession) -> bytes:
    target = await host.focused_target_id(session) or session.target_id
    # The host's own session: over another, Chrome drops the size the host holds the page at.
    page_session = await session.questions.watch(target)
    metrics_reply = await cdp_call(
        session.mux,
        "Page.getLayoutMetrics",
        session_id=page_session,
        timeout=_READ_TIMEOUT_SECONDS,
    )
    viewport = LayoutMetrics.model_validate(metrics_reply).css_visual_viewport
    shot = await cdp_call(
        session.mux,
        SCREENSHOT_METHOD,
        {
            "format": "jpeg",
            "quality": BROWSER_SHOT_QUALITY,
            "clip": {
                "x": viewport.page_x,
                "y": viewport.page_y,
                "width": viewport.client_width,
                "height": viewport.client_height,
                "scale": BROWSER_SHOT_WIDTH / max(viewport.client_width, 1),
            },
        },
        session_id=page_session,
        timeout=_READ_TIMEOUT_SECONDS,
    )
    return base64.b64decode(Screenshot.model_validate(shot).data)
