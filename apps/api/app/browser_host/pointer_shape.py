"""The shape a mouse pointer takes at a point of the page: a hand over a link, a bar over text.

The engine draws no pointer into its pictures and names its shape in no event, so it is
read from the page. Inside a cross-origin frame it reads as the frame's own.
"""

from __future__ import annotations

import re

from app.browser_host.cdp_mux import CdpMux, cdp_call
from app.browser_host.cdp_shapes import Evaluation

DEFAULT_SHAPE = "default"

_SHAPE_SCRIPT = """((x, y) => {
  let root = document, e = root.elementFromPoint(x, y);
  while (e) {
    let inner = null;
    if (e.shadowRoot) inner = e.shadowRoot;
    else if (e.tagName === 'IFRAME' && e.contentDocument) {
      const b = e.getBoundingClientRect();
      x -= b.x + e.clientLeft; y -= b.y + e.clientTop;
      inner = e.contentDocument;
    }
    const next = inner && inner.elementFromPoint(x, y);
    if (!next || next === e) break;
    root = inner; e = next;
  }
  if (!e) return 'default';
  const shape = getComputedStyle(e).cursor.split(',').pop().trim();
  if (shape !== 'auto') return shape;
  if (e.isContentEditable) return 'text';
  const caret = e.ownerDocument.caretRangeFromPoint(x, y);
  const words = caret && caret.startContainer;
  if (!words || words.nodeType !== 3 || words.parentElement !== e) return 'default';
  if (getComputedStyle(e).userSelect === 'none') return 'default';
  const line = e.ownerDocument.createRange();
  line.selectNodeContents(words);
  const over = [...line.getClientRects()].some(
    (b) => x >= b.left && x <= b.right && y >= b.top && y <= b.bottom);
  return over ? 'text' : 'default';
})"""
#: A shape's CSS keyword: what the page says goes into the viewer's own style.
_KEYWORD = re.compile(r"[a-z-]{1,20}")


async def read_pointer_shape(mux: CdpMux, page_session: str, x: float, y: float) -> str:
    """Return the CSS cursor keyword at a point of the page; the arrow when the page names none."""
    reply = await cdp_call(
        mux,
        "Runtime.evaluate",
        {"expression": f"{_SHAPE_SCRIPT}({x}, {y})", "returnByValue": True},
        session_id=page_session,
    )
    evaluation = Evaluation.model_validate(reply)
    shape = evaluation.result.value
    if evaluation.exception_details is not None or not isinstance(shape, str):
        return DEFAULT_SHAPE
    return shape if _KEYWORD.fullmatch(shape) else DEFAULT_SHAPE
