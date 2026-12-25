"""Where the page takes typing, for a phone: its keyboard opens only on a tap it already knows is on a field.

Only each field's place and kind are read, never what it holds. A field inside a
cross-origin frame is not seen; the viewer's Keyboard button covers it. A date or time
field is not here: the phone opens its own picker on it (native_controls.py).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.browser_host.cdp_mux import CdpMux, cdp_call
from app.browser_host.cdp_shapes import Evaluation

_TYPING_FIELDS_SCRIPT = """(() => {
  const untyped = new Set(['hidden', 'button', 'submit', 'reset', 'image', 'checkbox', 'radio',
    'file', 'range', 'color', 'date', 'time', 'month', 'week', 'datetime-local']);
  const found = [];
  const walk = (root, dx, dy) => {
    for (const e of root.querySelectorAll('*')) {
      if (e.shadowRoot) walk(e.shadowRoot, dx, dy);
      const frame = e.tagName === 'IFRAME' && e.contentDocument;
      const typed = (e.tagName === 'INPUT' && !untyped.has(e.type)) || e.tagName === 'TEXTAREA' ||
        (e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable));
      if (!frame && (!typed || e.disabled || e.readOnly)) continue;
      const b = e.getBoundingClientRect();
      if (!b.width || !b.height) continue;
      if (frame) { walk(frame, dx + b.x + e.clientLeft, dy + b.y + e.clientTop); continue; }
      const x = b.x + dx, y = b.y + dy;
      if (x + b.width < 0 || y + b.height < 0 || x > innerWidth || y > innerHeight) continue;
      found.push({x: Math.round(x), y: Math.round(y), width: Math.round(b.width),
        height: Math.round(b.height), type: e.tagName === 'INPUT' ? e.type : 'text',
        inputmode: e.inputMode || '', autocomplete: e.getAttribute('autocomplete') || ''});
    }
  };
  walk(document, 0, 0);
  return found;
})()"""


class TypingField(BaseModel):
    """One visible place to type: its box in page CSS pixels and the hints a phone picks its keyboard by."""

    model_config = ConfigDict(frozen=True)

    x: int
    y: int
    width: int
    height: int
    type: str
    inputmode: str
    autocomplete: str


_TYPING_FIELDS: TypeAdapter[list[TypingField]] = TypeAdapter(list[TypingField])


async def read_typing_fields(mux: CdpMux, page_session: str) -> list[TypingField]:
    """Return the fields on screen; none when the page's own script broke the read."""
    reply = await cdp_call(
        mux,
        "Runtime.evaluate",
        {"expression": _TYPING_FIELDS_SCRIPT, "returnByValue": True},
        session_id=page_session,
    )
    evaluation = Evaluation.model_validate(reply)
    if evaluation.exception_details is not None:
        return []
    return _TYPING_FIELDS.validate_python(evaluation.result.value)
