"""How the CDP gate reads the page a command would act on, through the client's own CDP session.

The mux routes these replies to the host, never to the client. A cross-origin frame is
another target: the inspector attaches to it itself, so a press or a key aimed into a
payment or sign-in frame is decided on what it reaches.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeVar

from pydantic import TypeAdapter, ValidationError

from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
    cdp_attach,
    cdp_call,
    cdp_detach,
)
from app.browser_host.cdp_shapes import (
    BoxModel,
    CdpModel,
    DescribedNode,
    Evaluation,
    FrameTree,
    LayoutMetrics,
    NodeAtLocation,
    ResolvedNode,
)
from app.browser_host.elements import (
    ELEMENT_FACTS_FUNCTION,
    FIELD_FACTS_SCRIPT,
    PAGE_ELEMENT,
    PAGE_FIELDS,
    SURROUNDINGS_FUNCTION,
    PageElement,
    Surroundings,
)
from app.browser_host.gate_records import SecretDocument
from app.browser_host.irreversible import FRAME_TAGS
from app.browser_host.sandbox_wire import CALL_FUNCTION_METHOD, EVALUATE_METHOD
from app.browser_host.user_only import typed_by_gaia_only
from app.constants.browser import UserOnlyStep

#: The address of the document a session drives.
URL_SCRIPT = "location.href"
#: How long one of the gate's own reads may take; the engine is on this host.
_GATE_READ_TIMEOUT_SECONDS = 5.0
#: The engine's answer when nothing is under the pointer: a press there reaches no element.
_NO_NODE_AT_LOCATION = "No node found at given location"
#: Frames inside frames the gate follows before it gives up and refuses.
_FRAME_DEPTH_LIMIT = 4
#: The element a click lands on, climbed to the control that owns it: a span to its button, a label to the
#: control it names, with the label's own name and ancestry, unless the label acts itself. Null for the blank
#: space of a container holding form controls, which a press reaches none of.
CLICKED_FACTS_FUNCTION = (
    "function() { const owner = this.closest && this.closest("
    "'button, a, input, select, textarea, summary, label, [role=button], [role=link], "
    "[role=checkbox], [role=switch], [role=radio], [role=menuitem], [role=option], [role=tab], "
    "[onclick]'); "
    "if (!owner && this.querySelector && this.querySelector('button, input, select, textarea')) "
    "return null; "
    f"const facts = {ELEMENT_FACTS_FUNCTION}; "
    "const names = owner && owner.tagName === 'LABEL' && !owner.hasAttribute('onclick') && owner.control; "
    "if (!names) return facts.call(owner || this); "
    "const reached = facts.call(names), clicked = facts.call(owner); "
    "return {...reached, label: clicked.label || reached.label, clicked_label: clicked.label, "
    "ancestry: [...reached.ancestry, ...clicked.ancestry]}; }"
)
#: The element with focus, down through open shadow roots and same-origin frames, as an object.
FOCUSED_ELEMENT_SCRIPT = """(() => {
  let e = document.activeElement;
  for (;;) {
    const inner = e && ((e.shadowRoot && e.shadowRoot.activeElement) ||
      (e.contentDocument && e.contentDocument.activeElement));
    if (!inner || inner === e) break;
    e = inner;
  }
  return !e || e === e.ownerDocument.body || e === e.ownerDocument.documentElement ? null : e;
})()"""


#: The lines of the page that name money or the card it is paid with, as they are read there.
MONEY_LINES_SCRIPT = """(() => {
  const money = /[$\u20ac\u00a3\u00a5\u20b9\u20a9\u20bd\u20ba\u0e3f]|\\b(?:USD|EUR|GBP|INR|JPY|CAD|AUD|BRL|CHF|SEK|NOK|DKK|PLN|kr|z\u0142|Rs)\\b/i;
  const card = /(?:[\u2022*x\u00b7]{2,}|ending(?: in| with)?)\\s*\\d{4}\\b/i;
  const text = (document.body && document.body.innerText) || '';
  const lines = text.split('\\n').map(line => line.replace(/\\s+/g, ' ').trim());
  const said = lines.filter(line => (/\\d/.test(line) && money.test(line)) || card.test(line));
  return [...new Set(said)].slice(0, 80).map(line => line.slice(0, 200));
})()"""


_LINES = TypeAdapter(list[str])
_Reply = TypeVar("_Reply", bound=CdpModel)


class GateUnreadable(RuntimeError):
    """Raised when the gate cannot read the page it must decide from."""


@dataclass(frozen=True, slots=True)
class Located:
    """An element the gate read: its backendNodeId (what a permit names) and its facts."""

    backend_node_id: int
    element: PageElement
    #: The CDP session it was read on: the frame's own when it sits in a cross-origin frame.
    cdp_session: str


def _discard(_frame: CdpFrame) -> None:
    """Swallow the events of a frame session the gate attached only to read."""


class PageInspector:
    """Reads the page a command would act on, through the client's own CDP session.

    A cross-origin frame is another target: the gate attaches to it itself and reads the
    element inside, so a click or a key aimed into a payment or sign-in frame is decided
    on what it reaches, never on the frame that wraps it.
    """

    def __init__(self, mux: CdpMux) -> None:
        self._mux = mux
        # frame id -> the gate's own CDP session on that frame's target.
        self._frames: dict[str, str] = {}

    async def close(self) -> None:
        """Detach every frame session the gate opened."""
        frames, self._frames = self._frames, {}
        for session in frames.values():
            try:
                await cdp_detach(self._mux, session, timeout=_GATE_READ_TIMEOUT_SECONDS)
            except (CdpCommandError, CDPTimeoutError):
                continue

    async def _call(
        self, method: str, params: CdpFrame, session: str, shape: type[_Reply]
    ) -> _Reply:
        reply = await cdp_call(
            self._mux,
            method,
            params,
            session_id=session or None,
            timeout=_GATE_READ_TIMEOUT_SECONDS,
        )
        return shape.model_validate(reply)

    async def _read_of(self, object_id: str, function: str, session: str) -> object:
        """Return what the gate's own function reads off a page object."""
        reply = await self._call(
            CALL_FUNCTION_METHOD,
            {"functionDeclaration": function, "objectId": object_id, "returnByValue": True},
            session,
            Evaluation,
        )
        return reply.result.value

    async def _facts_of(self, object_id: str, function: str, session: str) -> PageElement | None:
        return PAGE_ELEMENT.validate_python(await self._read_of(object_id, function, session))

    async def surroundings(self, located: Located) -> Surroundings:
        """Return what the page shows around a control, for the judge of a press its facts do not settle."""
        resolved = await self._call(
            "DOM.resolveNode",
            {"backendNodeId": located.backend_node_id},
            located.cdp_session,
            ResolvedNode,
        )
        return Surroundings.model_validate(
            await self._read_of(
                resolved.object.object_id, SURROUNDINGS_FUNCTION, located.cdp_session
            )
        )

    async def _inner_session(self, session: str, backend_node_id: int) -> str:
        """Return the gate's session on the cross-origin frame a frame element holds."""
        described = await self._call(
            "DOM.describeNode", {"backendNodeId": backend_node_id}, session, DescribedNode
        )
        frame_id = described.node.frame_id
        if frame_id is None:
            raise GateUnreadable("a frame element named no frame")
        if frame_id not in self._frames:
            self._frames[frame_id] = await cdp_attach(
                self._mux, frame_id, _discard, timeout=_GATE_READ_TIMEOUT_SECONDS
            )
        return self._frames[frame_id]

    async def _hit(self, session: str, x: float, y: float) -> Located | None:
        """Return the control shown at (x, y) of the session's viewport."""
        shown = await self._call("Page.getLayoutMetrics", {}, session, LayoutMetrics)
        # A press aims at the viewport, but this hit test takes document coordinates.
        x, y = x + shown.css_visual_viewport.page_x, y + shown.css_visual_viewport.page_y
        try:
            hit = await self._call(
                "DOM.getNodeForLocation",
                {"x": int(x), "y": int(y), "includeUserAgentShadowDOM": True},
                session,
                NodeAtLocation,
            )
        except CdpCommandError as exc:
            if _NO_NODE_AT_LOCATION in str(exc):
                return None
            raise
        backend = hit.backend_node_id
        if backend is None:
            return None
        resolved = await self._call(
            "DOM.resolveNode", {"backendNodeId": backend}, session, ResolvedNode
        )
        facts = await self._facts_of(resolved.object.object_id, CLICKED_FACTS_FUNCTION, session)
        return Located(backend, facts, session) if facts is not None else None

    async def element_at(self, session: str, x: float, y: float) -> Located | None:
        """Return the control a press at (x, y) reaches, inside any cross-origin frame; None for no element."""
        for _ in range(_FRAME_DEPTH_LIMIT):
            located = await self._hit(session, x, y)
            if located is None or located.element.tag not in FRAME_TAGS:
                return located
            box = await self._call(
                "DOM.getBoxModel", {"backendNodeId": located.backend_node_id}, session, BoxModel
            )
            content = box.model.content
            session = await self._inner_session(session, located.backend_node_id)
            x, y = x - float(content[0]), y - float(content[1])
        raise GateUnreadable("frames nested too deep")

    async def _focused_here(self, session: str) -> Located | None:
        reply = await self._call(
            EVALUATE_METHOD,
            {"expression": FOCUSED_ELEMENT_SCRIPT, "throwOnSideEffect": True},
            session,
            Evaluation,
        )
        object_id = reply.result.object_id
        if object_id is None:
            return None
        described = await self._call(
            "DOM.describeNode", {"objectId": object_id}, session, DescribedNode
        )
        facts = await self._facts_of(object_id, ELEMENT_FACTS_FUNCTION, session)
        return (
            Located(described.node.backend_node_id, facts, session) if facts is not None else None
        )

    async def focused(self, session: str) -> Located | None:
        """Return the element with focus, inside any cross-origin frame; None when only the page has it."""
        for _ in range(_FRAME_DEPTH_LIMIT):
            located = await self._focused_here(session)
            if located is None or located.element.tag not in FRAME_TAGS:
                return located
            session = await self._inner_session(session, located.backend_node_id)
        raise GateUnreadable("frames nested too deep")

    async def document(self, session: str) -> SecretDocument:
        """Return the document the session drives, as CDP names it: a navigation makes a new one."""
        tree = await self._call("Page.getFrameTree", {}, session, FrameTree)
        return SecretDocument(tree.frame_tree.frame.id, tree.frame_tree.frame.loader_id)

    async def typed_only_field(self, session: str) -> UserOnlyStep | None:
        """Return why only GAIA may type on the session's document (a password or code field); None without one."""
        reply = await self._call(
            EVALUATE_METHOD,
            # The gate's own read: innerText lays the page out, which V8 counts as a side effect.
            {"expression": FIELD_FACTS_SCRIPT, "returnByValue": True},
            session,
            Evaluation,
        )
        fields = PAGE_FIELDS.validate_python(reply.result.value)
        return next((step for field in fields if (step := typed_by_gaia_only(field))), None)

    async def url(self, session: str) -> str:
        """Return the URL of the document the session drives."""
        reply = await self._call(
            EVALUATE_METHOD,
            {"expression": URL_SCRIPT, "returnByValue": True, "throwOnSideEffect": True},
            session,
            Evaluation,
        )
        value = reply.result.value
        return value if isinstance(value, str) else ""

    async def money_lines(self, session: str) -> list[str]:
        """Return the lines of the session's document that name money or a card; none when it cannot be read."""
        try:
            reply = await self._call(
                EVALUATE_METHOD,
                # The gate's own read: innerText lays the page out, which V8 counts as a side effect.
                {"expression": MONEY_LINES_SCRIPT, "returnByValue": True},
                session,
                Evaluation,
            )
            return _LINES.validate_python(reply.result.value)
        except (CdpCommandError, CDPTimeoutError, ValidationError):
            # The page can break its own reading; the step stops all the same, with no price to show.
            return []
