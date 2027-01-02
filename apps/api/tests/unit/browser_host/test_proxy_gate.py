"""The final-step gate, deciding each gated command from what a fake engine says the page holds."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any, cast

import pytest

from app.browser_host import page_inspector, proxy_gate
from app.browser_host.attaching import ATTACH_TOO_LARGE, NAME_UNUSABLE, HeldFile, SessionFiles
from app.browser_host.cdp_mux import CdpCommandError, CdpFrame, CdpMux
from app.browser_host.cdp_shapes import GatedCommand, OpenDialog
from app.browser_host.elements import PAGE_ELEMENT, FormField, PageForm
from app.browser_host.gate_records import (
    GateRecord,
    PermitAction,
    PermitKey,
    Refusal,
    SecretDocument,
    code_hash,
)
from app.browser_host.page_inspector import PageInspector
from app.browser_host.proxy_gate import (
    CDP_REFUSED_CODE,
    CdpGate,
    is_side_effect_reply,
    picks_a_value,
    refusal_reply,
)
from app.browser_host.sandbox_wire import (
    ATTACH_FILE_METHOD,
    ATTACH_MAX_BYTES,
    CALL_FUNCTION_METHOD,
    DIALOG_METHOD,
    EVALUATE_METHOD,
    FILE_PART_METHOD,
    FOCUS_METHOD,
    INSERT_TEXT_METHOD,
    KEY_METHOD,
    MOUSE_METHOD,
    PAGE_STATE_SCRIPT,
    PICK_VALUE_FUNCTION,
    RefusalKind,
    StepAction,
)
from app.constants.browser import (
    BROWSER_REFUSAL_SUMMARY_MAX_CHARS,
    SECRET_PAGE_READ,
    IrreversibleKind,
    UserOnlyStep,
)
from tests.browser_factories import element, form
from tests.helpers import present
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_PAGE = "client-1"
_DOC = SecretDocument("frame-1", "loader-1")
_URL = "https://shop.test/cart"


class _Engine(FakeMux):
    """A FakeMux whose chosen methods answer with an engine error."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.errors: dict[str, Exception] = {}

    async def send_raw(
        self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        reply = await super().send_raw(method, params, session_id)
        if method in self.errors:
            raise self.errors[method]
        return reply


def _facts(
    label: str = "Name",
    *,
    tag: str = "input",
    input_type: str = "text",
    substantial: bool = False,
    default_button: dict[str, Any] | None = None,
    document_url: str = _URL,
    **overrides: Any,
) -> dict[str, Any]:
    """Return one element's facts as the page script reports them, in a form of 1 or 4 fields."""
    button = PAGE_ELEMENT.validate_python(default_button) if default_button else None
    owner = form(substantial=substantial, button=button)
    found = element(label, tag=tag, input_type=input_type, form=owner, document_url=document_url)
    return PAGE_ELEMENT.dump_python(found.model_copy(update=overrides), mode="json")


def _submit(label: str = "Place order") -> dict[str, Any]:
    return _facts(label, tag="button", input_type="submit", substantial=True)


def _value(facts: dict[str, Any] | list[str] | None) -> dict[str, Any]:
    return {"result": {"value": facts}}


def _at_point(engine: _Engine, *elements: tuple[int, dict[str, Any]]) -> None:
    """Have each press's hit test land on the next (backendNodeId, facts)."""
    engine.queues["DOM.getNodeForLocation"] = [{"backendNodeId": node} for node, _ in elements]
    engine.queues["DOM.resolveNode"] = [{"object": {"objectId": f"o{n}"}} for n, _ in elements]
    engine.queues[CALL_FUNCTION_METHOD] = [_value(facts) for _, facts in elements]


def _focused(engine: _Engine, *elements: tuple[int, dict[str, Any]]) -> None:
    """Have each focus read find the next (backendNodeId, facts)."""
    engine.queues[EVALUATE_METHOD] = [{"result": {"objectId": f"f{n}"}} for n, _ in elements]
    engine.queues["DOM.describeNode"] = [{"node": {"backendNodeId": n}} for n, _ in elements]
    engine.queues[CALL_FUNCTION_METHOD] = [_value(facts) for _, facts in elements]


#: V8 stopping an evaluation for its side effect: what the fake engine answers every evaluation.
_SIDE_EFFECT: dict[str, Any] = {
    "result": {"result": {"description": "EvalError: Possible side-effect in debug-evaluate"}}
}


def _gate(
    engine: _Engine, record: GateRecord | None = None, secrets: set[SecretDocument] | None = None
) -> tuple[CdpGate, GateRecord]:
    record = record or GateRecord()
    engine.exchange_reply = _SIDE_EFFECT
    documents = secrets if secrets is not None else set()
    return CdpGate(cast(CdpMux, engine), record, documents, SessionFiles(), engine.exchange), record


async def _decided(gate: CdpGate, message: dict[str, Any]) -> Refusal | None:
    """Run a command through the gate: the refusal that stopped it, or None when it reached the engine."""
    outcome = await gate.run(message)
    return outcome if isinstance(outcome, Refusal) else None


async def _refused(gate: CdpGate, message: dict[str, Any]) -> Refusal:
    refusal = await _decided(gate, message)
    assert refusal is not None
    return refusal


def _guarded(engine: _Engine) -> bool:
    """Whether the last evaluation reached the engine side-effect free."""
    return engine.exchanged[-1]["params"].get("throwOnSideEffect") is True


def _press(x: float = 10, y: float = 20, event: str = "mousePressed") -> dict[str, Any]:
    return {
        "id": 1,
        "method": MOUSE_METHOD,
        "sessionId": _PAGE,
        "params": {"type": event, "x": x, "y": y},
    }


def _key(key: str = "", text: str = "", event: str = "keyDown") -> dict[str, Any]:
    return {
        "id": 2,
        "method": KEY_METHOD,
        "sessionId": _PAGE,
        "params": {"type": event, "key": key, "text": text},
    }


_CTRL_V: dict[str, Any] = {"type": "keyDown", "windowsVirtualKeyCode": 86, "modifiers": 2}
_MIDDLE_PRESS: dict[str, Any] = {"type": "mousePressed", "x": 1, "y": 1, "button": "middle"}

#: The engine's answer to the gate's read of a page's fields when it has none.
_NO_FIELDS: dict[str, Any] = {"result": {"value": []}}


def _eval(code: str = "document.title = 'x'") -> dict[str, Any]:
    return {"id": 3, "method": EVALUATE_METHOD, "sessionId": _PAGE, "params": {"expression": code}}


@pytest.mark.parametrize(("after", "holds"), [(119.0, True), (121.0, False)])
def test_an_approval_lapses_two_minutes_after_it_is_given(
    monkeypatch: pytest.MonkeyPatch, after: float, holds: bool
) -> None:
    now = [1000.0]
    monkeypatch.setattr("app.browser_host.gate_records.time.monotonic", lambda: now[0])
    record = GateRecord()
    key = PermitKey(_PAGE, PermitAction.CLICK, "42")
    refusal = record.refuse(RefusalKind.NEEDS_APPROVAL, 'Click "Pay"', permit=key)
    record.permit(refusal.refusal_id)

    now[0] += after

    assert record.take(key) is holds


def test_a_refusal_reply_is_a_cdp_error_carrying_what_the_sandbox_relays() -> None:
    refusal = GateRecord().refuse(RefusalKind.NEEDS_APPROVAL, 'Click "Pay"')

    reply = refusal_reply(7, "stopped", refusal)

    assert reply["id"] == 7
    assert reply["error"]["code"] == CDP_REFUSED_CODE
    assert reply["error"]["message"] == "stopped"
    assert json.loads(reply["error"]["data"]) == {
        "gaia_refusal": {
            "refusal_id": refusal.refusal_id,
            "kind": "needs_approval",
            "summary": 'Click "Pay"',
        }
    }
    assert "data" not in refusal_reply(8, "refused")["error"]


@pytest.mark.parametrize(
    ("reply", "side_effect"),
    [
        (
            {
                "result": {
                    "result": {"description": "EvalError: Possible side-effect in debug-evaluate"}
                }
            },
            True,
        ),
        ({"result": {"result": {"description": "TypeError: x is undefined"}}}, False),
        ({"result": {"result": {"type": "object"}}}, False),
        ({"result": {"result": {"description": 7}}}, False),
        ({"result": {"result": "not an object"}}, False),
        ({"result": "not an object"}, False),
        ({}, False),
    ],
)
def test_only_v8_s_side_effect_refusal_reads_as_one(
    reply: dict[str, Any], side_effect: bool
) -> None:
    assert is_side_effect_reply(reply) is side_effect


#: What the page shows around a control, as the gate's own read reports it.
_AROUND: dict[str, Any] = {
    "title": "Panier",
    "around": "Total 49,99 €",
    "markup": "<button>Acheter</button>",
}


def _unsettled(engine: _Engine, presses: int = 1, **overrides: Any) -> None:
    """Have each press reach a script button only its words could settle, node 42."""
    facts = _facts("Acheter", tag="button", input_type="button", **overrides)
    _at_point(engine, *((42, facts) for _ in range(presses)))
    engine.queues["DOM.resolveNode"].insert(1, {"object": {"objectId": "o42"}})
    engine.queues[CALL_FUNCTION_METHOD].insert(1, _value(_AROUND))


async def test_a_button_no_rule_settles_is_held_with_what_the_page_shows_around_it() -> None:
    engine = _Engine()
    _unsettled(engine)
    gate, _ = _gate(engine)

    refusal = await _refused(gate, _press())

    assert (refusal.kind, refusal.final) == (RefusalKind.NEEDS_CHECK, None)
    assert (refusal.summary, refusal.code, refusal.url) == ('Click "Acheter"', "", _URL)
    # The judge reads the page's own letters, not their escapes.
    assert "49,99 €" in refusal.control
    assert json.loads(refusal.control) == {
        "press": "Click",
        "label": "Acheter",
        "tag": "button",
        "type": "button",
        "role": "",
        "markup": "<button>Acheter</button>",
        "form_fields": ["text"],
        "form_sends": "",
        "form_button": "",
        "page_title": "Panier",
        "text_around": "Total 49,99 €",
    }


async def test_a_held_button_s_form_is_described_by_its_fields_and_its_own_button() -> None:
    engine = _Engine()
    button = PAGE_ELEMENT.validate_python(_facts("Suivant", tag="button", input_type="button"))
    owner = PageForm(
        fields=(FormField(type="password", autocomplete="current-password"),),
        frames=0,
        default_button=button,
        toggle_texts=(),
        sends="POST /orders",
    )
    _unsettled(engine, form=owner)
    gate, _ = _gate(engine)

    control = json.loads((await _refused(gate, _press())).control)

    assert (control["form_fields"], control["form_button"], control["form_sends"]) == (
        ["password current-password"],
        "Suivant",
        "POST /orders",
    )


async def test_a_held_button_in_no_form_is_said_to_send_none() -> None:
    engine = _Engine()
    _unsettled(engine, form=None)
    gate, _ = _gate(engine)

    control = json.loads((await _refused(gate, _press())).control)

    assert (control["form_fields"], control["form_button"], control["form_sends"]) == ([], "", "")


async def test_a_press_judged_harmless_goes_through_once_and_answers_no_confirm() -> None:
    """The user approved nothing, so a "Delete everything?" that press opens still asks them."""
    engine = _Engine()
    _unsettled(engine, presses=2)
    gate, record = _gate(engine)
    held = await _refused(gate, _press())

    record.permit(held.refusal_id)

    assert await _decided(gate, _press()) is None
    assert not record.holds(PermitKey(_PAGE, PermitAction.DIALOG, ""))
    assert not record.holds(PermitKey(_PAGE, PermitAction.CLICK, "42"))


async def test_a_press_judged_final_waits_for_the_user_and_answers_its_confirm() -> None:
    engine = _Engine()
    _unsettled(engine, presses=2)
    gate, record = _gate(engine)
    held = await _refused(gate, _press())

    judged = record.judge(held.refusal_id, IrreversibleKind.PAY, held.summary)
    assert judged.kind is RefusalKind.NEEDS_APPROVAL
    record.permit(held.refusal_id)

    assert await _decided(gate, _press()) is None
    assert record.holds(PermitKey(_PAGE, PermitAction.DIALOG, ""))


@pytest.mark.regression
async def test_a_press_on_a_scrolled_page_is_decided_at_the_spot_it_is_shown() -> None:
    engine = _Engine()
    engine.responses["Page.getLayoutMetrics"] = {
        "cssVisualViewport": {"pageX": 5, "pageY": 1660, "clientWidth": 1280, "clientHeight": 800}
    }
    _at_point(engine, (42, _submit()))
    gate, _ = _gate(engine)

    assert await _decided(gate, _press(150, 770)) is not None

    assert engine.params_for("Page.getLayoutMetrics") == [{}]
    (hit,) = engine.params_for("DOM.getNodeForLocation")
    assert (present(hit)["x"], present(hit)["y"]) == (155, 2430)


_INDIA: list[Any] = [{"value": "India"}]


def _pick(function: str, arguments: list[Any] | None) -> dict[str, Any]:
    return {
        "id": 4,
        "method": CALL_FUNCTION_METHOD,
        "sessionId": _PAGE,
        "params": {
            "functionDeclaration": function,
            "objectId": "o1",
            "arguments": arguments,
        },
    }


async def test_gaias_own_picker_sets_a_value_unchecked() -> None:
    engine = _Engine()
    gate, _ = _gate(engine)

    assert await _decided(gate, _pick(PICK_VALUE_FUNCTION, _INDIA)) is None
    assert not _guarded(engine)


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(_pick(PICK_VALUE_FUNCTION + "; pay()", _INDIA), id="code added to it"),
        pytest.param(_pick(PICK_VALUE_FUNCTION, None), id="no arguments"),
        pytest.param(_pick(PICK_VALUE_FUNCTION, [{"objectId": "o9"}]), id="an object for its text"),
        pytest.param(
            _pick(PICK_VALUE_FUNCTION, [{"value": "a"}, {"value": "b"}]), id="more than one"
        ),
    ],
)
async def test_anything_but_the_exact_picker_is_checked(command: dict[str, Any]) -> None:
    engine = _Engine()
    engine.responses[EVALUATE_METHOD] = _NO_FIELDS
    gate, _ = _gate(engine)

    assert (await _refused(gate, command)).kind is RefusalKind.NEEDS_CHECK
    assert _guarded(engine)
    assert picks_a_value(GatedCommand.model_validate(command)) is False


_CV = b"cv"


async def test_gaias_own_settle_read_is_never_held_even_on_a_page_holding_a_secret() -> None:
    """Prod run fbc00d39: a site that wraps its DOM functions had every read held, so each action waited 7 s."""
    engine = _Engine()
    gate, _ = _gate(engine, secrets={_DOC})

    assert await _decided(gate, _eval(PAGE_STATE_SCRIPT)) is None
    assert engine.exchanged == [_eval(PAGE_STATE_SCRIPT)]


async def test_the_settle_read_with_code_added_to_it_is_checked() -> None:
    gate, _ = _gate(_Engine())

    held = await _refused(gate, _eval(PAGE_STATE_SCRIPT + "; pay()"))

    assert held.kind is RefusalKind.NEEDS_CHECK


def _part(data: bytes) -> dict[str, Any]:
    params = {"data": base64.b64encode(data).decode()}
    return {"id": 5, "method": FILE_PART_METHOD, "sessionId": _PAGE, "params": params}


async def _attach(gate: CdpGate, *parts: bytes, name: str = "cv.pdf") -> CdpFrame | Refusal:
    """Send a file in parts, then name the field it goes in, as the helper does."""
    for part in parts:
        await gate.run(_part(part))
    params = {"objectId": "o1", "name": name}
    return await gate.run(
        {"id": 6, "method": ATTACH_FILE_METHOD, "sessionId": _PAGE, "params": params}
    )


def _file_field(engine: _Engine, *nodes: int, kept: tuple[str, ...] = ()) -> None:
    """Have each attach reach the next file field, by its backendNodeId, which keeps the files named."""
    engine.responses[CALL_FUNCTION_METHOD] = _value(list(kept))
    engine.queues["DOM.describeNode"] = [{"node": {"backendNodeId": node}} for node in nodes]
    engine.responses[EVALUATE_METHOD] = {"result": {"value": _URL}}


async def test_a_file_waits_for_the_user_and_then_goes_in_once() -> None:
    engine = _Engine()
    _file_field(engine, 7, 7, 7)
    gate, record = _gate(engine)

    held = await _attach(gate, b"c", b"v")

    assert isinstance(held, Refusal)
    assert (held.kind, held.final) == (RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SEND)
    assert (held.summary, held.url) == ('Attach "cv.pdf" (1 KB)', _URL)
    assert held.permit == PermitKey(
        _PAGE, PermitAction.ATTACH, f"7:{HeldFile('cv.pdf', _CV).digest}"
    )
    assert engine.exchanged == []
    record.permit(held.refusal_id)
    assert not isinstance(await _attach(gate, _CV), Refusal)
    (sent,) = engine.exchanged
    assert (sent["method"], sent["sessionId"]) == ("DOM.setFileInputFiles", _PAGE)
    assert sent["params"]["objectId"] == "o1"
    (path,) = map(Path, sent["params"]["files"])
    assert (path.name, path.read_bytes()) == ("cv.pdf", _CV)
    assert engine.params_for("DOM.describeNode") == [{"objectId": "o1"}] * 2
    assert isinstance(await _attach(gate, _CV), Refusal)


@pytest.mark.parametrize(
    ("node", "name", "data"),
    [
        pytest.param(7, "taxes.pdf", _CV, id="another name"),
        pytest.param(7, "cv.pdf", b"tax", id="other bytes under the same name"),
        pytest.param(8, "cv.pdf", _CV, id="another field"),
    ],
)
async def test_an_approval_lets_in_only_the_file_the_user_saw_in_the_field_they_saw(
    node: int, name: str, data: bytes
) -> None:
    engine = _Engine()
    _file_field(engine, 7, node)
    gate, record = _gate(engine)
    held = await _attach(gate, _CV)
    assert isinstance(held, Refusal)
    record.permit(held.refusal_id)

    again = await _attach(gate, data, name=name)

    assert isinstance(again, Refusal)
    assert again.kind is RefusalKind.NEEDS_APPROVAL
    assert engine.exchanged == []


async def test_a_field_that_takes_several_files_keeps_the_ones_it_has() -> None:
    engine = _Engine()
    _file_field(engine, 7, 7, 7, 7)
    gate, record = _gate(engine)
    for name in ("a.pdf", "b.pdf"):
        held = await _attach(gate, _CV, name=name)
        assert isinstance(held, Refusal)
        record.permit(held.refusal_id)
        await _attach(gate, _CV, name=name)
        engine.responses[CALL_FUNCTION_METHOD] = _value(["a.pdf", "never-attached.pdf"])

    names = [[Path(p).name for p in sent["params"]["files"]] for sent in engine.exchanged]
    assert names == [["a.pdf"], ["a.pdf", "b.pdf"]]


async def test_an_attach_that_names_no_field_asks_the_engine_for_none() -> None:
    engine = _Engine()
    engine.errors["DOM.describeNode"] = CdpCommandError({"message": "no such object"})
    gate, _ = _gate(engine)

    refusal = await gate.run({"id": 6, "method": ATTACH_FILE_METHOD, "params": {"name": "cv.pdf"}})

    assert isinstance(refusal, Refusal)
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert engine.params_for("DOM.describeNode") == [{"objectId": ""}]


async def test_a_file_whose_name_the_disk_cannot_take_is_refused() -> None:
    gate, _ = _gate(_Engine())

    refusal = await _attach(gate, _CV, name="..")

    assert isinstance(refusal, Refusal)
    assert (refusal.kind, refusal.summary) == (RefusalKind.FORBIDDEN, NAME_UNUSABLE)


async def test_a_part_is_kept_on_the_host_and_answered_with_what_it_holds() -> None:
    engine = _Engine()
    gate, _ = _gate(engine)

    assert await gate.run(_part(b"abc")) == {"result": {"held": 3}}
    assert await gate.run(_part(b"de")) == {"result": {"held": 5}}
    assert engine.exchanged == []


async def test_a_file_too_large_is_refused_before_anyone_is_asked() -> None:
    gate, _ = _gate(_Engine())
    await gate.run(_part(b"x" * ATTACH_MAX_BYTES))

    refusal = await _refused(gate, _part(b"x"))

    assert (refusal.kind, refusal.summary) == (RefusalKind.FORBIDDEN, ATTACH_TOO_LARGE)


async def test_a_click_on_a_final_button_waits_for_its_permit_and_then_goes_through_once() -> None:
    engine = _Engine()
    _at_point(engine, (42, _submit()), (42, _submit()), (42, _submit()))
    gate, record = _gate(engine)

    refusal = await _decided(gate, _press(10.7, 20.2))

    assert refusal is not None
    assert refusal.kind is RefusalKind.NEEDS_APPROVAL
    assert refusal.summary == 'Click "Place order"'
    assert refusal.url == _URL
    assert (refusal.final, refusal.user_only) == (IrreversibleKind.PAY, None)
    assert refusal.permit == PermitKey(_PAGE, PermitAction.CLICK, "42")
    assert engine.params_for("DOM.getNodeForLocation")[0] == {
        "x": 10,
        "y": 20,
        "includeUserAgentShadowDOM": True,
    }
    assert [s for m, _, s in engine.calls if m == "DOM.getNodeForLocation"] == [_PAGE]
    read = engine.params_for(CALL_FUNCTION_METHOD)[0]
    assert read is not None
    assert set(read) == {"functionDeclaration", "objectId", "returnByValue"}
    assert (read["objectId"], read["returnByValue"]) == ("o42", True)

    record.permit(refusal.refusal_id)
    assert await _decided(gate, _press()) is None
    assert record.holds(PermitKey(_PAGE, PermitAction.DIALOG, ""))
    assert await _decided(gate, _press()) is not None


async def test_a_final_button_without_a_label_is_named_by_its_tag() -> None:
    engine = _Engine()
    _at_point(engine, (1, _submit("")))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.summary == "Click the button"


async def test_a_submit_that_accepts_terms_says_so() -> None:
    engine = _Engine()
    terms = _submit("Create account")
    terms["form"]["toggle_texts"] = ["I agree to the Terms of Service"]
    _at_point(engine, (1, terms))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.summary == 'Click "Create account", accepting I agree to the Terms of Service'


async def test_every_term_a_submit_accepts_is_named() -> None:
    engine = _Engine()
    terms = _submit("Create account")
    terms["form"]["toggle_texts"] = ["I agree to the Terms", "I agree to the Privacy Policy"]
    _at_point(engine, (1, terms))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.summary == (
        'Click "Create account", accepting I agree to the Terms; I agree to the Privacy Policy'
    )


async def test_a_click_on_an_ordinary_field_or_on_nothing_goes_through() -> None:
    engine = _Engine()
    _at_point(engine, (5, _facts("Name")))
    gate, record = _gate(engine)

    assert await _decided(gate, _press()) is None

    engine.errors["DOM.getNodeForLocation"] = CdpCommandError(
        {"code": -32000, "message": "No node found at given location"}
    )
    assert await _decided(gate, _press()) is None
    assert not record.refusals


async def test_a_hit_naming_no_node_or_no_element_goes_through() -> None:
    engine = _Engine()
    engine.queues["DOM.getNodeForLocation"] = [{}, {"backendNodeId": 3}]
    engine.queues["DOM.resolveNode"] = [{"object": {"objectId": "o3"}}]
    engine.queues[CALL_FUNCTION_METHOD] = [_value(None)]
    gate, _ = _gate(engine)

    assert await _decided(gate, _press()) is None
    assert await _decided(gate, _press()) is None


@pytest.mark.parametrize("event", ["mouseMoved", "mouseReleased", "mouseWheel"])
async def test_a_pointer_event_that_is_not_a_press_is_never_read(event: str) -> None:
    engine = _Engine()
    gate, _ = _gate(engine)

    assert await _decided(gate, _press(event=event)) is None
    assert engine.calls == []


async def test_a_press_into_a_cross_origin_frame_is_decided_on_the_button_inside() -> None:
    engine = _Engine(
        responses={
            "DOM.getBoxModel": {"model": {"content": [100, 50, 300, 50, 300, 250, 100, 250]}},
            "DOM.describeNode": {"node": {"backendNodeId": 1, "frameId": "pay-frame"}},
        }
    )
    _at_point(engine, (7, _facts("", tag="iframe")), (9, _submit("Pay now")))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press(150, 80))

    assert refusal is not None
    assert refusal.summary == 'Click "Pay now"'
    assert refusal.permit == PermitKey(_PAGE, PermitAction.CLICK, "9")
    inner = engine.attached[0]
    hits = [(p, s) for m, p, s in engine.calls if m == "DOM.getNodeForLocation"]
    assert hits[1] == ({"x": 50, "y": 30, "includeUserAgentShadowDOM": True}, inner)
    assert engine.params_for("Target.attachToTarget") == [
        {"targetId": "pay-frame", "flatten": True}
    ]

    await gate.close()
    assert engine.detached == [inner]


async def test_a_frame_session_is_attached_once_and_a_failed_detach_does_not_stop_close() -> None:
    engine = _Engine(
        responses={
            "DOM.getBoxModel": {"model": {"content": [0, 0]}},
            "DOM.describeNode": {"node": {"backendNodeId": 1, "frameId": "f"}},
        }
    )
    _at_point(
        engine,
        (7, _facts("", tag="iframe")),
        (8, _facts("Name")),
        (7, _facts("", tag="iframe")),
        (8, _facts("Name")),
    )
    gate, _ = _gate(engine)

    assert await _decided(gate, _press()) is None
    assert await _decided(gate, _press()) is None
    assert len(engine.attached) == 1
    engine.emit({"method": "Page.frameNavigated", "sessionId": engine.attached[0], "params": {}})

    engine.errors["Target.detachFromTarget"] = CdpCommandError({"message": "gone"})
    await gate.close()
    await gate.close()
    assert engine.detached == engine.attached


async def test_a_frame_element_naming_no_frame_is_refused() -> None:
    engine = _Engine(
        responses={
            "DOM.getBoxModel": {"model": {"content": [0, 0]}},
            "DOM.describeNode": {"node": {"backendNodeId": 1}},
        }
    )
    _at_point(engine, (7, _facts("", tag="frame")))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "(a frame element named no frame)" in refusal.summary


async def test_frames_nested_past_the_limit_are_refused() -> None:
    engine = _Engine(
        responses={
            "DOM.getBoxModel": {"model": {"content": [0, 0]}},
            "DOM.describeNode": {"node": {"backendNodeId": 1, "frameId": "f"}},
        }
    )
    _at_point(engine, *[(n, _facts("", tag="iframe")) for n in range(4)])
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "(frames nested too deep)" in refusal.summary
    assert len(engine.params_for("DOM.getNodeForLocation")) == 4


async def test_a_page_the_gate_cannot_read_refuses_the_step() -> None:
    engine = _Engine()
    engine.errors["DOM.getNodeForLocation"] = CdpCommandError({"message": "Target closed"})
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert refusal.summary == (
        "The page could not be checked before this step (CdpCommandError); try again"
    )
    assert refusal.permit is None


async def test_a_click_on_the_browser_s_own_warning_page_is_the_users_alone() -> None:
    engine = _Engine()
    warning = _facts("Proceed", tag="button", document_url="chrome-error://chromewebdata/")
    _at_point(engine, (1, warning))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.USER_ONLY
    assert (refusal.final, refusal.user_only) == (None, UserOnlyStep.SECURITY_WARNING)
    assert refusal.summary == 'Click "Proceed"'
    assert refusal.permit is None
    assert refusal.url == "chrome-error://chromewebdata/"


@pytest.mark.regression
async def test_a_press_whose_control_cannot_be_read_is_refused_not_let_through() -> None:
    """A form with a field named "id" made the gate's read throw, and the press went through unasked."""
    engine = _Engine()
    _at_point(engine, (3, _submit("Place order")))
    engine.queues[CALL_FUNCTION_METHOD] = [
        {"result": {"value": None}, "exceptionDetails": {"text": "m.toLowerCase is not a function"}}
    ]
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert refusal.summary == (
        "The page could not be checked before this step "
        "(the page broke the read: m.toLowerCase is not a function); try again"
    )


@pytest.mark.parametrize(
    ("key", "text"),
    [
        ("Enter", ""),
        ("NumpadEnter", ""),
        ("", "\r"),
        ("", "\n"),
        ("", "\r\n"),
        ("", "\r\r"),
        ("", "a\r"),
    ],
)
async def test_enter_in_a_form_whose_enter_submits_is_its_submit(key: str, text: str) -> None:
    engine = _Engine()
    field = _facts("Message", substantial=True, default_button=_submit("Send"))
    _focused(engine, (4, field))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _key(key, text))

    assert refusal is not None
    assert refusal.kind is RefusalKind.NEEDS_APPROVAL
    assert refusal.summary == 'Press Enter in "Message"'
    assert refusal.permit == PermitKey(_PAGE, PermitAction.ENTER, "4")
    assert present(engine.params_for(EVALUATE_METHOD)[0])["throwOnSideEffect"] is True


@pytest.mark.parametrize(("key", "text"), [(" ", ""), ("Space", ""), ("Spacebar", ""), ("", " ")])
async def test_space_on_a_focused_final_button_is_its_click(key: str, text: str) -> None:
    engine = _Engine()
    _focused(engine, (6, _submit("Delete account")))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _key(key, text))

    assert refusal is not None
    assert refusal.summary == 'Press Space on "Delete account"'
    assert refusal.permit == PermitKey(_PAGE, PermitAction.SPACE, "6")


@pytest.mark.parametrize("event", ["keyDown", "rawKeyDown", "char"])
async def test_a_letter_typed_into_a_password_field_is_the_users_alone(event: str) -> None:
    engine = _Engine()
    _focused(engine, (2, _facts("Password", input_type="password")))
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _key("a", "a", event))

    assert refusal is not None
    assert refusal.kind is RefusalKind.USER_ONLY
    assert (refusal.final, refusal.user_only) == (None, UserOnlyStep.PASSWORD_FIELD)
    assert refusal.url == _URL
    assert refusal.summary == proxy_gate.TYPED_ONLY_SUMMARY.format(label="Password")


async def test_a_letter_in_an_ordinary_field_and_a_key_release_go_through() -> None:
    engine = _Engine()
    _focused(engine, (2, _facts("Search")))
    gate, _ = _gate(engine)

    assert await _decided(gate, _key("a", "a")) is None
    assert await _decided(gate, _key("Enter", "", "keyUp")) is None
    assert await _decided(gate, _key("Tab", "")) is None
    assert await _decided(gate, _key("", "\x7f")) is None
    assert engine.methods.count(EVALUATE_METHOD) == 1


async def test_a_key_with_only_the_page_focused_goes_through() -> None:
    engine = _Engine()
    engine.queues[EVALUATE_METHOD] = [{"result": {}}, {"result": {"objectId": "f1"}}]
    engine.queues["DOM.describeNode"] = [{"node": {"backendNodeId": 1}}]
    engine.queues[CALL_FUNCTION_METHOD] = [_value(None)]
    gate, _ = _gate(engine)

    assert await _decided(gate, _key("Enter")) is None
    assert await _decided(gate, _key("Enter")) is None


async def test_focus_inside_a_cross_origin_frame_is_followed_to_its_field() -> None:
    engine = _Engine()
    engine.queues[EVALUATE_METHOD] = [
        {"result": {"objectId": "outer"}},
        {"result": {"objectId": "inner"}},
    ]
    engine.queues["DOM.describeNode"] = [
        {"node": {"backendNodeId": 7}},
        {"node": {"backendNodeId": 7, "frameId": "login-frame"}},
        {"node": {"backendNodeId": 8}},
    ]
    engine.queues[CALL_FUNCTION_METHOD] = [
        _value(_facts("", tag="iframe")),
        _value(_facts("Password", input_type="password")),
    ]
    gate, _ = _gate(engine)

    refusal = await _decided(
        gate, {"id": 4, "method": INSERT_TEXT_METHOD, "sessionId": _PAGE, "params": {"text": "x"}}
    )

    assert refusal is not None
    assert refusal.kind is RefusalKind.USER_ONLY
    evaluations = [s for m, _, s in engine.calls if m == EVALUATE_METHOD]
    assert evaluations == [_PAGE, engine.attached[0]]


async def test_inserted_text_into_an_ordinary_field_or_with_nothing_focused_goes_through() -> None:
    engine = _Engine()
    engine.queues[EVALUATE_METHOD] = [{"result": {}}]
    gate, _ = _gate(engine)
    insert = {"id": 4, "method": INSERT_TEXT_METHOD, "sessionId": _PAGE, "params": {"text": "x"}}

    assert await _decided(gate, insert) is None
    _focused(engine, (1, _facts("Name")))
    assert await _decided(gate, insert) is None


async def test_focus_nested_past_the_limit_is_refused() -> None:
    engine = _Engine()
    engine.queues[EVALUATE_METHOD] = [{"result": {"objectId": f"f{n}"}} for n in range(4)]
    engine.responses["DOM.describeNode"] = {"node": {"backendNodeId": 1, "frameId": "f"}}
    engine.queues[CALL_FUNCTION_METHOD] = [_value(_facts("", tag="iframe"))] * 4
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _key("Enter"))

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "(frames nested too deep)" in refusal.summary


def _dialog(accept: bool = True) -> dict[str, Any]:
    return {"id": 5, "method": DIALOG_METHOD, "sessionId": _PAGE, "params": {"accept": accept}}


def _opened(kind: str, message: str = "Delete this?") -> dict[str, Any]:
    return {
        "method": "Page.javascriptDialogOpening",
        "sessionId": _PAGE,
        "params": {"type": kind, "message": message, "url": "https://shop.test/cart"},
    }


@pytest.mark.parametrize("kind", ["confirm", "prompt", "beforeunload"])
async def test_ok_to_a_committing_dialog_waits_for_its_permit(kind: str) -> None:
    gate, record = _gate(_Engine())
    gate.note_event(_opened(kind))

    refusal = await _decided(gate, _dialog())

    assert refusal is not None
    assert refusal.kind is RefusalKind.NEEDS_APPROVAL
    assert refusal.summary == 'Answer OK to the page\'s question "Delete this?"'
    assert (refusal.final, refusal.url) == (IrreversibleKind.DELETE, "https://shop.test/cart")
    assert refusal.permit == PermitKey(_PAGE, PermitAction.DIALOG, "")
    record.permit(refusal.refusal_id)
    assert await _decided(gate, _dialog()) is None
    assert await _decided(gate, _dialog()) is not None


async def test_an_approved_click_lets_the_confirm_it_opens_through_and_no_later_one() -> None:
    engine = _Engine()
    _at_point(engine, (42, _submit()), (42, _submit()))
    gate, record = _gate(engine)
    held = await _decided(gate, _press())
    assert held is not None
    record.permit(held.refusal_id)

    assert await _decided(gate, _press()) is None
    gate.note_event(_opened("confirm"))
    assert await _decided(gate, _dialog()) is None


async def test_an_approved_click_that_opened_no_confirm_leaves_no_permit_for_a_later_one() -> None:
    engine = _Engine()
    _at_point(engine, (42, _submit()), (42, _submit()))
    gate, record = _gate(engine)
    held = await _decided(gate, _press())
    assert held is not None
    record.permit(held.refusal_id)
    assert await _decided(gate, _press()) is None

    assert await _decided(gate, _press(event="mouseReleased")) is None
    gate.note_event(_opened("confirm"))

    assert await _decided(gate, _dialog()) is not None


async def test_a_page_question_of_any_length_is_kept_to_one_bounded_summary() -> None:
    gate, _ = _gate(_Engine())
    gate.note_event(_opened("confirm", "Delete this? " + "x" * 5000))

    refusal = await _decided(gate, _dialog())

    assert refusal is not None
    assert len(refusal.summary) <= BROWSER_REFUSAL_SUMMARY_MAX_CHARS
    assert refusal.summary.startswith("Answer OK to the page's question \"Delete this?")
    assert refusal.summary.endswith("…")


async def test_a_command_the_gate_has_no_rule_for_reaches_the_engine_and_its_reply_comes_back() -> (
    None
):
    engine = _Engine()
    gate, _ = _gate(engine)
    focus = {"id": 9, "method": FOCUS_METHOD, "sessionId": _PAGE, "params": {"backendNodeId": 4}}

    outcome = await gate.run(focus)

    assert outcome == _SIDE_EFFECT
    assert engine.exchanged == [focus]


async def test_ok_to_a_confirm_whose_words_name_no_final_step_is_held_as_unreadable() -> None:
    gate, _ = _gate(_Engine())
    gate.note_event(_opened("confirm", "Are you sure?"))

    refusal = await _decided(gate, _dialog())

    assert refusal is not None
    assert (refusal.kind, refusal.final) == (RefusalKind.NEEDS_APPROVAL, None)


async def test_an_alert_a_dismissal_and_a_closed_dialog_go_through() -> None:
    gate, record = _gate(_Engine())
    gate.note_event(_opened("alert"))
    assert await _decided(gate, _dialog()) is None

    gate.note_event(_opened("confirm"))
    assert await _decided(gate, _dialog(accept=False)) is None
    gate.note_event({"method": "Page.javascriptDialogClosed", "sessionId": _PAGE, "params": {}})
    assert await _decided(gate, _dialog()) is None
    assert not record.refusals


async def test_a_dialog_opened_on_another_session_does_not_hold_this_one() -> None:
    gate, _ = _gate(_Engine())
    gate.note_event({**_opened("confirm"), "sessionId": "other"})

    assert await _decided(gate, _dialog()) is None


async def test_the_next_dialog_resolves_with_its_type_and_message() -> None:
    gate, _ = _gate(_Engine())
    waiter = gate.next_dialog()
    done = gate.next_dialog()
    done.cancel()

    gate.note_event(_opened("confirm", "Sure?"))

    assert waiter.result() == OpenDialog(
        type="confirm", message="Sure?", url="https://shop.test/cart"
    )
    later = gate.next_dialog()
    assert not later.done()


async def test_a_dialog_named_without_its_type_or_message_reads_as_empty() -> None:
    gate, _ = _gate(_Engine())
    waiter = gate.next_dialog()

    gate.note_event({"method": "Page.javascriptDialogOpening", "sessionId": _PAGE, "params": {}})

    assert waiter.result() == OpenDialog()


async def test_a_dialog_closing_where_none_was_open_is_ignored() -> None:
    gate, _ = _gate(_Engine())

    gate.note_event({"method": "Page.javascriptDialogClosed", "sessionId": _PAGE, "params": {}})

    assert await _decided(gate, _dialog()) is None


async def test_an_ungated_command_is_let_through_unread() -> None:
    engine = _Engine()
    gate, _ = _gate(engine)

    assert await _decided(gate, {"id": 1, "method": "DOM.getDocument", "params": {}}) is None
    assert engine.calls == []


async def test_an_evaluation_runs_side_effect_free_until_its_code_is_permitted_once() -> None:
    engine = _Engine(
        responses={EVALUATE_METHOD: {"result": {"value": _URL}}},
        queues={EVALUATE_METHOD: [_NO_FIELDS]},
    )
    gate, record = _gate(engine)
    message = _eval()

    refusal = await _refused(gate, message)
    assert engine.exchanged[-1]["params"] == {
        "expression": "document.title = 'x'",
        "throwOnSideEffect": True,
    }
    assert "throwOnSideEffect" not in message["params"]
    assert refusal.kind is RefusalKind.NEEDS_CHECK
    assert refusal.summary == "Run page JavaScript that changes the page"
    assert refusal.url == _URL
    assert refusal.code == "document.title = 'x'"
    assert refusal.permit == PermitKey(_PAGE, PermitAction.CODE, code_hash("document.title = 'x'"))

    record.permit(refusal.refusal_id)
    assert await gate.run(message) == _SIDE_EFFECT
    assert engine.exchanged[-1] == message
    await gate.run(message)
    assert _guarded(engine)


def _attached(session: str, target: str = "page-1") -> dict[str, Any]:
    return {
        "method": "Target.attachedToTarget",
        "params": {"sessionId": session, "targetInfo": {"targetId": target, "type": "page"}},
    }


async def test_a_permit_outlives_the_connection_that_was_refused() -> None:
    engine = _Engine(
        responses={EVALUATE_METHOD: {"result": {"value": _URL}}},
        queues={EVALUATE_METHOD: [_NO_FIELDS]},
    )
    _at_point(engine, (42, _submit()), (42, _submit()))
    first, record = _gate(engine)
    first.note_event(_attached(_PAGE))
    code_refusal = await _refused(first, _eval())
    click_refusal = await _decided(first, _press())
    assert click_refusal is not None
    record.permit(code_refusal.refusal_id)
    record.permit(click_refusal.refusal_id)

    second, _ = _gate(engine, record)
    second.note_event(_attached("client-2"))
    second.note_event(_attached("client-3", "page-2"))
    second.note_event({"method": "Target.attachedToTarget", "params": {"sessionId": "client-2"}})
    rerun = {**_eval(), "sessionId": "client-2"}

    await second.run({**rerun, "sessionId": "client-3"})
    assert _guarded(engine)
    await second.run(rerun)
    assert engine.exchanged[-1] == rerun
    assert await _decided(second, {**_press(), "sessionId": "client-2"}) is None


def _call_on(object_id: str, *arguments: object) -> dict[str, Any]:
    return {
        "id": 9,
        "method": CALL_FUNCTION_METHOD,
        "sessionId": _PAGE,
        "params": {
            "functionDeclaration": "function() { this.click(); }",
            "objectId": object_id,
            "arguments": [{"value": a} for a in arguments],
        },
    }


async def test_a_function_call_is_permitted_only_on_the_element_and_arguments_it_was_judged_on() -> (
    None
):
    """this.click() judged harmless on a menu must not then click the Pay button."""
    engine = _Engine()
    gate, record = _gate(engine)

    refusal = await _refused(gate, _call_on("menu"))
    record.permit(refusal.refusal_id)

    assert refusal.code == '(function() { this.click(); }).apply(...["menu", []])'
    # The object it was on is the cell's own: nobody else can send the call again.
    assert refusal.info().action is None
    await gate.run(_call_on("pay"))
    assert _guarded(engine)
    await gate.run(_call_on("menu", "x"))
    assert _guarded(engine)
    await gate.run(_call_on("menu"))
    assert not _guarded(engine)


async def test_held_page_javascript_can_be_sent_again_as_it_was() -> None:
    gate, _ = _gate(_Engine())
    assert (await _refused(gate, _eval())).info().action is StepAction.CODE


async def test_a_stopped_press_keeps_the_element_and_its_name_so_it_can_be_taken_again() -> None:
    final, unsettled = _Engine(), _Engine()
    _at_point(final, (7, _submit("Send it")))
    _unsettled(unsettled)
    for engine, kind, node, label in (
        (final, RefusalKind.NEEDS_APPROVAL, 7, "Send it"),
        (unsettled, RefusalKind.NEEDS_CHECK, 42, "Acheter"),
    ):
        info = (await _refused(_gate(engine)[0], _press())).info()
        assert (info.kind, info.action, info.node) == (kind, StepAction.CLICK, node)
        assert info.label == label


async def test_a_function_call_sent_without_a_declaration_is_held_as_calling_nothing() -> None:
    gate, _ = _gate(_Engine())
    call = {
        "id": 9,
        "method": CALL_FUNCTION_METHOD,
        "sessionId": _PAGE,
        "params": {"objectId": "pay"},
    }

    refusal = await _refused(gate, call)

    assert refusal.code == '().apply(...["pay", null])'


async def test_a_refusal_whose_page_url_cannot_be_read_names_none() -> None:
    engine = _Engine()
    engine.errors[EVALUATE_METHOD] = CdpCommandError({"message": "context gone"})
    gate, _ = _gate(engine)

    refusal = await _refused(gate, {"id": 1, "method": EVALUATE_METHOD, "params": {}})

    assert refusal.url == ""
    assert refusal.code == ""


@pytest.mark.parametrize(
    ("field", "named"),
    [
        ({"input_type": "password"}, "a password field"),
        ({"autocomplete": "one-time-code"}, "a one-time-code field"),
    ],
)
async def test_changing_page_javascript_on_a_page_with_a_secret_field_waits_for_the_user(
    field: dict[str, Any], named: str
) -> None:
    fields = {"result": {"value": [_facts("Email"), _facts("Secret", **field)]}}
    engine = _Engine(
        responses={EVALUATE_METHOD: {"result": {"value": _URL}}},
        queues={EVALUATE_METHOD: [fields]},
    )
    gate, record = _gate(engine)
    message = _eval("document.querySelector('#pw').value = 'guess'")

    refusal = await _refused(gate, message)

    assert (refusal.kind, refusal.summary, refusal.url, refusal.code) == (
        RefusalKind.NEEDS_APPROVAL,
        proxy_gate.JS_ON_TYPED_ONLY_PAGE,
        _URL,
        "document.querySelector('#pw').value = 'guess'",
    ), named
    assert refusal.info().action is StepAction.CODE
    record.permit(refusal.refusal_id)
    await gate.run(message)
    assert engine.exchanged[-1] == message


async def test_a_page_whose_fields_cannot_be_read_refuses_its_changing_javascript() -> None:
    engine = _Engine(queues={EVALUATE_METHOD: [{"result": {"value": "not a list"}}]})
    gate, _ = _gate(engine)

    refusal = await _refused(gate, _eval())

    assert (refusal.kind, refusal.permit) == (RefusalKind.FORBIDDEN, None)
    assert "ValidationError" in refusal.summary


async def test_a_page_url_that_is_not_text_reads_as_none() -> None:
    engine = _Engine(
        responses={EVALUATE_METHOD: {"result": {"value": 3}}},
        queues={EVALUATE_METHOD: [_NO_FIELDS]},
    )
    gate, _ = _gate(engine)

    assert (await _refused(gate, _eval())).url == ""


async def test_no_page_holding_a_secret_means_no_read_is_held() -> None:
    engine = _Engine()
    gate, _ = _gate(engine)
    engine.exchange_reply = {"result": {"result": {"value": "Cart"}}}

    assert await gate.run(_eval("document.title")) == engine.exchange_reply
    assert engine.calls == []


async def test_page_javascript_on_a_document_holding_a_secret_waits_for_a_check() -> None:
    engine = _Engine(
        responses={
            "Page.getFrameTree": {
                "frameTree": {"frame": {"id": "frame-1", "loaderId": "loader-1"}}
            },
            EVALUATE_METHOD: {"result": {"value": _URL}},
        }
    )
    gate, record = _gate(engine, secrets={_DOC})
    read = _eval("document.querySelector('#pw').value.length")

    refusal = await _refused(gate, read)

    assert engine.exchanged == []
    assert refusal.kind is RefusalKind.NEEDS_CHECK
    assert refusal.summary == SECRET_PAGE_READ
    assert refusal.url == _URL
    assert refusal.code == "document.querySelector('#pw').value.length"
    key = PermitKey(_PAGE, PermitAction.SECRET_READ, code_hash(refusal.code))
    assert refusal.permit == key
    assert [s for m, _, s in engine.calls if m == "Page.getFrameTree"] == [_PAGE]

    record.permit(refusal.refusal_id)
    for _ in range(2):
        assert (await _refused(gate, read)).summary != SECRET_PAGE_READ
    assert (await _refused(gate, _eval("other()"))).summary == SECRET_PAGE_READ


async def test_a_read_on_a_secret_s_document_whose_address_cannot_be_read_is_refused() -> None:
    engine = _Engine(
        responses={
            "Page.getFrameTree": {"frameTree": {"frame": {"id": "frame-1", "loaderId": "loader-1"}}}
        }
    )
    engine.errors[EVALUATE_METHOD] = CdpCommandError({"message": "gone"})
    gate, _ = _gate(engine, secrets={_DOC})

    refusal = await _refused(gate, _eval())

    assert (refusal.kind, refusal.permit) == (RefusalKind.FORBIDDEN, None)
    assert "CdpCommandError" in refusal.summary


async def test_a_reload_of_a_page_whose_address_cannot_be_read_is_refused_naming_why() -> None:
    engine = _Engine()
    engine.errors[EVALUATE_METHOD] = CdpCommandError({"message": "gone"})
    gate, _ = _gate(engine)

    load = await _refused(gate, {"id": 3, "method": "Page.reload", "sessionId": _PAGE})

    assert (load.kind, load.permit) == (RefusalKind.FORBIDDEN, None)
    assert "CdpCommandError" in load.summary


async def test_a_held_function_call_runs_side_effect_free_with_its_params_as_sent() -> None:
    engine = _Engine()
    gate, _ = _gate(engine)
    call = _call_on("menu", "x")

    await gate.run(call)

    assert engine.exchanged == [{**call, "params": {**call["params"], "throwOnSideEffect": True}}]


async def test_after_a_navigation_the_new_document_reads_freely() -> None:
    engine = _Engine(
        responses={
            "Page.getFrameTree": {"frameTree": {"frame": {"id": "frame-1", "loaderId": "next"}}}
        }
    )
    gate, _ = _gate(engine, secrets={_DOC})

    assert (await _refused(gate, _eval("document.title"))).summary != SECRET_PAGE_READ


@pytest.mark.parametrize(
    ("error", "named"),
    [
        (CdpCommandError({"message": "gone"}), "CdpCommandError"),
        (TimeoutError(), "CDPTimeoutError"),
    ],
    ids=["engine", "wedged"],
)
async def test_a_page_whose_document_cannot_be_read_refuses_its_javascript(
    error: Exception, named: str
) -> None:
    engine = _Engine()
    engine.errors["Page.getFrameTree"] = error
    gate, _ = _gate(engine, secrets={_DOC})

    refusal = await _refused(gate, _eval())

    assert refusal.kind is RefusalKind.FORBIDDEN
    assert named in refusal.summary


async def test_a_wedged_engine_refuses_a_gated_step() -> None:
    engine = _Engine()
    engine.errors["DOM.getNodeForLocation"] = TimeoutError()
    gate, _ = _gate(engine)

    refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "CDPTimeoutError" in refusal.summary


async def test_held_page_javascript_on_a_page_whose_address_cannot_be_read_is_refused_not_held_siteless() -> (
    None
):
    engine = _Engine()
    engine.errors[EVALUATE_METHOD] = TimeoutError()
    gate, _ = _gate(engine)

    refusal = await _refused(gate, _eval())

    assert (refusal.kind, refusal.permit) == (RefusalKind.FORBIDDEN, None)
    assert "CDPTimeoutError" in refusal.summary


async def test_a_frame_tree_without_its_frame_refuses_the_javascript() -> None:
    engine = _Engine(responses={"Page.getFrameTree": {"frameTree": {}}})
    gate, _ = _gate(engine, secrets={_DOC})

    refusal = await _refused(gate, _eval())

    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "ValidationError" in refusal.summary


async def test_a_press_sent_on_the_browser_connection_is_refused_as_unreadable() -> None:
    engine = _Engine()
    _at_point(engine, (42, _submit()))
    gate, _ = _gate(engine)
    press = _press()
    del press["sessionId"]

    refusal = await _decided(gate, press)

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert [s for _, _, s in engine.calls] == [None]


async def test_one_frame_session_failing_to_detach_does_not_keep_the_next_attached() -> None:
    engine = _Engine(responses={"DOM.getBoxModel": {"model": {"content": [0, 0]}}})
    engine.queues["DOM.describeNode"] = [
        {"node": {"backendNodeId": 1, "frameId": "f1"}},
        {"node": {"backendNodeId": 1, "frameId": "f2"}},
    ]
    _at_point(
        engine,
        (7, _facts("", tag="iframe")),
        (8, _facts("Name")),
        (9, _facts("", tag="iframe")),
        (8, _facts("Name")),
    )
    gate, _ = _gate(engine)
    assert await _decided(gate, _press()) is None
    assert await _decided(gate, _press()) is None
    engine.errors["Target.detachFromTarget"] = CdpCommandError({"message": "gone"})

    await gate.close()

    assert engine.detached == engine.attached == ["attach-1", "attach-2"]


@pytest.mark.parametrize("wedged", ["DOM.getNodeForLocation", "Target.attachToTarget"])
async def test_a_read_the_engine_never_answers_refuses_at_the_gate_s_timeout(
    wedged: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_inspector, "_GATE_READ_TIMEOUT_SECONDS", 0.01)
    engine = _Engine(
        responses={
            "DOM.getBoxModel": {"model": {"content": [0, 0]}},
            "DOM.describeNode": {"node": {"backendNodeId": 1, "frameId": "f"}},
        },
        hang_on=wedged,
    )
    _at_point(engine, (7, _facts("", tag="iframe")))
    gate, _ = _gate(engine)

    async with asyncio.timeout(1):
        refusal = await _decided(gate, _press())

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "CDPTimeoutError" in refusal.summary


async def test_closing_with_a_wedged_engine_returns_at_the_gate_s_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(page_inspector, "_GATE_READ_TIMEOUT_SECONDS", 0.01)
    engine = _Engine(
        responses={
            "DOM.getBoxModel": {"model": {"content": [0, 0]}},
            "DOM.describeNode": {"node": {"backendNodeId": 1, "frameId": "f"}},
        },
        hang_on="Target.detachFromTarget",
    )
    _at_point(engine, (7, _facts("", tag="iframe")), (8, _facts("Name")))
    gate, _ = _gate(engine)
    assert await _decided(gate, _press()) is None

    await gate.close()

    assert engine.hanging == 1


async def test_a_press_naming_no_point_is_read_at_the_page_s_origin() -> None:
    engine = _Engine()
    _at_point(engine, (1, _facts("Name")))
    gate, _ = _gate(engine)

    await _decided(gate, {**_press(), "params": {"type": "mousePressed"}})

    assert engine.params_for("DOM.getNodeForLocation") == [
        {"x": 0, "y": 0, "includeUserAgentShadowDOM": True}
    ]


async def test_the_inspector_reads_each_element_on_the_session_it_was_found_on() -> None:
    engine = _Engine()
    _at_point(engine, (42, _submit()))
    _focused(engine, (3, _facts("Name")))
    engine.queues[CALL_FUNCTION_METHOD] = [_value(_submit()), _value(_facts("Name"))]
    inspector = PageInspector(cast(CdpMux, engine))

    pressed = await inspector.element_at(_PAGE, 1, 2)
    focused = await inspector.focused(_PAGE)

    assert pressed is not None
    assert focused is not None
    assert (pressed.backend_node_id, pressed.cdp_session) == (42, _PAGE)
    assert (focused.backend_node_id, focused.cdp_session) == (3, _PAGE)


async def test_the_inspector_reads_the_url_and_document_without_side_effects() -> None:
    engine = _Engine(
        responses={
            EVALUATE_METHOD: {"result": {"value": _URL}},
            "Page.getFrameTree": {"frameTree": {"frame": {"id": "frame-1", "loaderId": "l1"}}},
        }
    )
    inspector = PageInspector(cast(CdpMux, engine))

    assert await inspector.url(_PAGE) == _URL
    assert await inspector.document(_PAGE) == SecretDocument("frame-1", "l1")
    assert engine.params_for(EVALUATE_METHOD) == [
        {"expression": "location.href", "returnByValue": True, "throwOnSideEffect": True}
    ]
    assert engine.params_for("Page.getFrameTree") == [{}]


@pytest.mark.parametrize(
    "params",
    [{"type": "mousePressed", "x": "left"}, {"type": ["mousePressed"]}],
    ids=["point-not-a-number", "type-not-a-string"],
)
async def test_a_command_whose_params_the_gate_cannot_read_is_refused(
    params: dict[str, Any],
) -> None:
    engine = _Engine()
    gate, _ = _gate(engine)

    refusal = await _decided(gate, {**_press(), "params": params})

    assert refusal is not None
    assert refusal.kind is RefusalKind.FORBIDDEN
    assert "ValidationError" in refusal.summary
    assert engine.calls == []


async def test_page_javascript_whose_params_the_gate_cannot_read_is_refused() -> None:
    engine = _Engine()
    gate, _ = _gate(engine, secrets={_DOC})

    refusal = await _refused(gate, {**_eval(), "params": {"expression": ["x"]}})

    assert engine.exchanged == []
    assert (refusal.kind, refusal.permit) == (RefusalKind.FORBIDDEN, None)
    assert "ValidationError" in refusal.summary
    assert engine.calls == []


@pytest.mark.parametrize(
    ("message", "says"),
    [
        (_key("v") | {"params": _CTRL_V}, "type the text"),
        (_key("x") | {"params": {"type": "keyDown", "commands": ["paste"]}}, "type the text"),
        (_press() | {"params": _MIDDLE_PRESS}, "Ctrl+click"),
    ],
    ids=["ctrl-v", "paste-command", "middle-click"],
)
async def test_the_sandbox_cannot_paste_the_clipboard_every_user_shares(
    message: dict[str, Any], says: str
) -> None:
    engine = _Engine()
    gate, _ = _gate(engine)

    refusal = await _refused(gate, message)

    assert (refusal.kind, refusal.permit) == (RefusalKind.FORBIDDEN, None)
    assert says in refusal.summary
    assert engine.calls == []
    assert engine.exchanged == []
