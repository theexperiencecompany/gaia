"""Text the user's device gives whole (a paste, an autofill), offered to the page before it is typed.

A page may take a paste itself: six one-digit code boxes spread one code over them all. A code
a phone autofills into the first of them must reach the page as a paste too, or it is cut to a digit.
"""

from __future__ import annotations

from app.browser_host.cdp_mux import CdpCommandError, CdpMux, cdp_call
from app.browser_host.cdp_shapes import Evaluation, ResolvedNode
from app.browser_host.page_inspector import GateUnreadable, PageInspector
from app.browser_host.sandbox_wire import CALL_FUNCTION_METHOD

_OFFER_PASTE = """function(text, pasted) {
  if (!pasted && !(this.maxLength > 0 && this.maxLength < text.length)) return true;
  const data = new DataTransfer();
  data.setData('text/plain', text);
  return this.dispatchEvent(new ClipboardEvent('paste',
    {clipboardData: data, bubbles: true, cancelable: true, composed: true}));
}"""


async def taken_by_page(mux: CdpMux, page_session: str, text: str, *, pasted: bool) -> bool:
    """Offer text where the page has focus, inside any frame, and say whether the page took it itself.

    Text that was not pasted is offered only to a field too short to hold it.
    """
    inspector = PageInspector(mux)
    try:
        focused = await inspector.focused(page_session)
        if focused is None:
            return False
        node = ResolvedNode.model_validate(
            await cdp_call(
                mux,
                "DOM.resolveNode",
                {"backendNodeId": focused.backend_node_id},
                session_id=focused.cdp_session,
            )
        )
        offered = Evaluation.model_validate(
            await cdp_call(
                mux,
                CALL_FUNCTION_METHOD,
                {
                    "functionDeclaration": _OFFER_PASTE,
                    "objectId": node.object.object_id,
                    "arguments": [{"value": text}, {"value": pasted}],
                    "returnByValue": True,
                },
                session_id=focused.cdp_session,
            )
        )
    except (CdpCommandError, GateUnreadable):
        # The focused element went away or cannot be read: the text is still typed.
        return False
    finally:
        await inspector.close()
    # dispatchEvent answers false once a listener has handled the paste itself.
    return offered.result.value is False
