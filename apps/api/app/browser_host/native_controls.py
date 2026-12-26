"""The controls Chrome draws outside the page: a dropdown's list, a date, time or colour picker.

A streamed page never shows them, so the viewer is told where each one is and lays its own
over it, and what the user picks there is put into the page. GAIA's script runs in an
isolated world, where the page's own code can neither see nor change it.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.browser_host.cdp_mux import CdpMux, cdp_call
from app.browser_host.cdp_shapes import Evaluation, IsolatedWorld

_WORLD = "gaia"

_READ_SCRIPT = """(() => {
  const kinds = new Set(['date', 'time', 'month', 'week', 'datetime-local', 'color']);
  const known = globalThis.known ||= {ids: new WeakMap(), elements: new Map(), next: 1};
  const found = [];
  const walk = (root, dx, dy) => {
    for (const e of root.querySelectorAll('*')) {
      if (e.shadowRoot) walk(e.shadowRoot, dx, dy);
      if (e.tagName === 'IFRAME' && e.contentDocument) {
        const f = e.getBoundingClientRect();
        walk(e.contentDocument, dx + f.x + e.clientLeft, dy + f.y + e.clientTop);
        continue;
      }
      const list = e.tagName === 'SELECT' && !e.multiple && e.size <= 1;
      if (!list && !(e.tagName === 'INPUT' && kinds.has(e.type) && !e.readOnly)) continue;
      if (e.matches(':disabled')) continue;
      const view = e.ownerDocument.defaultView;
      const b = e.getBoundingClientRect();
      const left = Math.max(b.left, 0), right = Math.min(b.right, view.innerWidth);
      const top = Math.max(b.top, 0), bottom = Math.min(b.bottom, view.innerHeight);
      if (right <= left || bottom <= top) continue;
      const hit = root.elementFromPoint((left + right) / 2, (top + bottom) / 2);
      if (hit !== e && !e.contains(hit)) continue;
      if (!known.ids.has(e)) {
        known.ids.set(e, known.next);
        known.elements.set(known.next++, new WeakRef(e));
      }
      const label = e.labels && e.labels[0] ? e.labels[0].innerText : '';
      found.push({id: known.ids.get(e), kind: list ? 'select' : e.type,
        x: Math.round(b.x + dx), y: Math.round(b.y + dy),
        width: Math.round(b.width), height: Math.round(b.height),
        label: (e.getAttribute('aria-label') || label || '').trim(),
        value: list ? '' : e.value, selected: list ? e.selectedIndex : -1,
        min: e.min || '', max: e.max || '', step: e.step || '',
        options: list ? [...e.options].map(o => ({label: o.label,
          group: o.parentElement.tagName === 'OPTGROUP' ? o.parentElement.label : '',
          disabled: o.disabled || !!o.parentElement.disabled, hidden: o.hidden})) : []});
    }
  };
  walk(document, 0, 0);
  return found;
})()"""

_PICK_FUNCTION = """((id, choice) => {
  const e = globalThis.known?.elements.get(id)?.deref();
  if (!e || !e.isConnected || e.matches(':disabled')) return false;
  e.focus();
  if (e.tagName === 'SELECT') {
    const option = e.options[choice];
    if (!option || option.disabled) return false;
    e.selectedIndex = choice;
  } else {
    e.value = String(choice);
  }
  e.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
  e.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
})"""


class ListOption(BaseModel):
    """One line of a dropdown."""

    model_config = ConfigDict(frozen=True)

    label: str
    group: str
    disabled: bool
    hidden: bool


class NativeControl(BaseModel):
    """One such control on screen: its box in page CSS pixels, what it holds and what it takes."""

    model_config = ConfigDict(frozen=True)

    id: int
    kind: Literal["select", "date", "time", "month", "week", "datetime-local", "color"]
    x: int
    y: int
    width: int
    height: int
    label: str
    value: str
    selected: int
    min: str
    max: str
    step: str
    options: list[ListOption]


_CONTROLS: TypeAdapter[list[NativeControl]] = TypeAdapter(list[NativeControl])


async def _run(mux: CdpMux, target_id: str, page_session: str, expression: str) -> Evaluation:
    """Run GAIA's script beside the page's own; a page's target and its main frame share an id."""
    world = IsolatedWorld.model_validate(
        await cdp_call(
            mux,
            "Page.createIsolatedWorld",
            {"frameId": target_id, "worldName": _WORLD},
            session_id=page_session,
        )
    )
    return Evaluation.model_validate(
        await cdp_call(
            mux,
            "Runtime.evaluate",
            {
                "expression": expression,
                "contextId": world.execution_context_id,
                "returnByValue": True,
            },
            session_id=page_session,
        )
    )


async def read_native_controls(
    mux: CdpMux, target_id: str, page_session: str
) -> list[NativeControl]:
    """Return the controls on screen that a user could press."""
    evaluation = await _run(mux, target_id, page_session, _READ_SCRIPT)
    if evaluation.exception_details is not None:
        return []
    return _CONTROLS.validate_python(evaluation.result.value)


async def pick(
    mux: CdpMux, target_id: str, page_session: str, control_id: int, choice: int | str
) -> bool:
    """Put the user's choice into a control, as picking it would; False when it is gone or refuses it."""
    arguments = f"{json.dumps(control_id)}, {json.dumps(choice)}"
    evaluation = await _run(mux, target_id, page_session, f"{_PICK_FUNCTION}({arguments})")
    return evaluation.result.value is True
