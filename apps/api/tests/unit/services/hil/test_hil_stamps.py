"""The gate reads browser_submit's kind off the host's record of the stop, and any kind it cannot read asks."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.agents.tools.execute.resolver import ResolvedTool
from app.browser_host.page_reads import PASSWORD_SET
from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import FieldValue, RefusalInfo
from app.constants.browser import IrreversibleKind, UserOnlyStep
from app.constants.execute import EXECUTE_TOOL_NAME
from app.models.hil_models import HILPreferences
from app.schemas.browser import BrowserSecret
from app.services.browser import host_client, live
from app.services.browser.names import browser_key
from app.services.browser.paused import PausedBrowser, save_paused, take_paused
from app.services.browser.secrets import RunSecrets
from app.services.browser.stopped import NO_LIVE_BROWSER
from app.services.browser.store import FinalStep, StoppedStep, save_record, take_record
from app.services.hil import stamps
from app.services.hil.policy import asks_every_time, resolve_policy
from app.services.hil.stamps import stamped, stamped_request
from app.services.hil.utils import WhyAsked, unpack_tool_call
from shared.py.approvals import HilAskReason, HilGuardSource
from tests.browser_factories import refusal_info
from tests.factories import make_tool
from tests.helpers import captured_wide_event
from tests.unit.services.browser.conftest import (
    FakeHostClient,
    browser_owner,
    live_browser,
    record,
)
from tests.unit.services.hil.conftest import CONVERSATION_ID, USER_ID, make_request

pytestmark = pytest.mark.usefixtures("fake_redis")

_SUBMIT = "browser_submit"
#: The model claims a harmless kind and another site; the gate never believes either.
_ARGS: dict[str, object] = {
    "refusal_id": "r1",
    "why": "Pays.",
    "kind": "submit",
    "site": "elsewhere.test",
}


def _refusal(
    kind: RefusalKind,
    step: IrreversibleKind | UserOnlyStep | None = None,
    summary: str = "Click Pay $20",
) -> RefusalInfo:
    return refusal_info(kind, step=step, summary=summary)


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> FakeHostClient:
    fake = FakeHostClient()
    fake.fields = [
        FieldValue(label="Full name", value="Ada"),
        FieldValue(label="Phone", value="98"),
    ]
    monkeypatch.setattr(host_client, "read_refusal", fake.read_refusal)
    monkeypatch.setattr(host_client, "read_fields", fake.read_fields)
    return fake


async def _open() -> None:
    await save_record(CONVERSATION_ID, record(user_id=USER_ID))


async def _stamped(args: dict[str, object] = _ARGS) -> dict[str, object]:
    return await stamped(_SUBMIT, args, USER_ID, CONVERSATION_ID)


async def test_a_stopped_click_is_stamped_with_the_hosts_kind_step_site_and_session(
    host: FakeHostClient,
) -> None:
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY)

    stamped_args = await _stamped()

    assert stamped_args == {
        **_ARGS,
        "kind": "pay",
        "step": "Click Pay $20",
        "site": "shop.test",
        "filled_in": "Full name: Ada\nPhone: 98",
        "session": "s1",
    }


async def test_held_page_javascript_is_stamped_with_the_step_its_check_found(
    host: FakeHostClient,
) -> None:
    await _open()
    host.refusals["r1"] = _refusal(
        RefusalKind.NEEDS_APPROVAL, IrreversibleKind.DELETE, summary="Deletes the saved card"
    )

    stamped_args = await _stamped()

    assert (stamped_args["kind"], stamped_args["step"]) == ("delete", "Deletes the saved card")


@pytest.mark.parametrize(
    "refusal",
    [
        _refusal(RefusalKind.NEEDS_CHECK),
        _refusal(RefusalKind.USER_ONLY, UserOnlyStep.HUMAN_CHECK),
        None,
    ],
    ids=["unchecked-javascript", "user-only", "unknown-refusal"],
)
async def test_a_stop_whose_kind_cannot_be_read_stamps_none(
    host: FakeHostClient, refusal: RefusalInfo | None
) -> None:
    await _open()
    if refusal is not None:
        host.refusals["r1"] = refusal

    assert (await _stamped())["kind"] is None


async def test_held_page_javascript_not_yet_checked_still_names_its_step_and_site(
    host: FakeHostClient,
) -> None:
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)

    stamped_args = await _stamped()

    assert (stamped_args["step"], stamped_args["site"]) == ("Click Pay $20", "shop.test")


async def test_a_stop_whose_words_name_no_kind_still_names_its_step_and_site(
    host: FakeHostClient,
) -> None:
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL)

    stamped_args = await _stamped()

    assert (stamped_args["kind"], stamped_args["step"], stamped_args["site"]) == (
        None,
        "Click Pay $20",
        "shop.test",
    )


async def test_another_users_browser_reads_no_kind(host: FakeHostClient) -> None:
    await save_record(CONVERSATION_ID, record(user_id="65a1b2c3d4e5f6a7b8c9d0ff"))
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SUBMIT)

    async with captured_wide_event() as event:
        stamped = await _stamped()

    assert stamped == {
        **_ARGS,
        "kind": None,
        "step": None,
        "site": None,
        "filled_in": None,
        "session": None,
    }
    assert [(warning["error_type"], warning["error"]) for warning in event["warnings"]] == [
        ("LookupError", NO_LIVE_BROWSER)
    ]


async def test_the_gate_never_reopens_a_paused_browser(host: FakeHostClient) -> None:
    paused = PausedBrowser(user_id=USER_ID, task="Buy", source=None, url="https://shop.test/pay")
    await save_paused(CONVERSATION_ID, paused)

    assert (await _stamped())["kind"] is None
    assert await take_paused(CONVERSATION_ID) == paused


async def test_a_named_browsers_stop_is_read_from_that_browser_alone(host: FakeHostClient) -> None:
    """Approving Tally must never send Luma."""
    await save_record(browser_key(CONVERSATION_ID, "Tally"), record("s-tally", USER_ID))
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SUBMIT)

    assert (await _stamped({**_ARGS, "browser": "Tally"}))["session"] == "s-tally"
    assert (await _stamped({**_ARGS, "browser": "Luma"}))["session"] is None


async def test_an_approval_given_after_the_browser_paused_reads_as_it_did_when_asked(
    host: FakeHostClient,
) -> None:
    """Four forms reviewed an hour later: every one was refused, its live browser gone."""
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SUBMIT)
    asked = await _stamped()
    await take_record(CONVERSATION_ID)
    step = FinalStep(final=IrreversibleKind.SUBMIT, summary="Click Pay $20", site="shop.test")
    paused = PausedBrowser(
        user_id=USER_ID,
        task="Buy",
        source=None,
        url="https://shop.test/pay",
        fields=host.fields,
        stopped=StoppedStep(refusal_id="r1", session_id="s1", step=step),
    )
    await save_paused(CONVERSATION_ID, paused)

    assert await _stamped() == asked
    assert (await _stamped({**_ARGS, "refusal_id": "r2"}))["kind"] is None


@pytest.mark.parametrize(
    ("holder", "stopped"),
    [("65a1b2c3d4e5f6a7b8c9d0ff", True), (USER_ID, False)],
    ids=["another-users", "stopped-at-nothing"],
)
async def test_a_paused_browser_that_cannot_vouch_for_the_stop_reads_no_kind(
    host: FakeHostClient, holder: str, stopped: bool
) -> None:
    step = FinalStep(final=IrreversibleKind.SUBMIT, summary="Click Pay", site="shop.test")
    paused = PausedBrowser(user_id=holder, task="Buy", source=None, url="https://shop.test/pay")
    if stopped:
        paused.stopped = StoppedStep(refusal_id="r1", session_id="s1", step=step)
    await save_paused(CONVERSATION_ID, paused)

    async with captured_wide_event() as event:
        assert (await _stamped())["kind"] is None
    assert [warning["error"] for warning in event["warnings"]] == [NO_LIVE_BROWSER]


async def test_a_paused_named_browsers_stop_is_read_under_its_own_name(
    host: FakeHostClient,
) -> None:
    step = FinalStep(final=IrreversibleKind.SUBMIT, summary="Click Join", site="tally.so")
    paused = PausedBrowser(user_id=USER_ID, task="Join", source=None, url="https://tally.so/f")
    paused.stopped = StoppedStep(refusal_id="r1", session_id="s-tally", step=step)
    await save_paused(browser_key(CONVERSATION_ID, "Tally"), paused)

    assert (await _stamped({**_ARGS, "browser": "Tally"}))["session"] == "s-tally"
    assert (await _stamped({**_ARGS, "refusal_id": "r2", "browser": "Tally"}))["session"] is None


async def test_arguments_with_no_refusal_read_no_kind(host: FakeHostClient) -> None:
    await _open()

    assert (await _stamped({"why": "Pays."}))["kind"] is None


@pytest.mark.parametrize("mode", ["always_allow", "always_ask", "auto"])
async def test_a_step_whose_kind_was_not_read_asks_whatever_the_user_allowed(
    monkeypatch: pytest.MonkeyPatch, host: FakeHostClient, mode: str
) -> None:
    request = await stamped_request(
        make_request(name=_SUBMIT, args=dict(_ARGS), tool=make_tool(name=_SUBMIT))
    )
    allowed = HILPreferences.model_validate(
        {
            "mode": mode,
            "tool_overrides": {
                "browser_submit": False,
                "browser_submit:submit": False,
                "browser_submit:send": False,
                "browser_submit:agree": False,
            },
        }
    )

    async def preferences(user_id: str) -> HILPreferences:
        return allowed

    monkeypatch.setattr("app.services.hil.policy.get_hil_preferences", preferences)
    assert asks_every_time(_SUBMIT, unpack_tool_call(request).args)
    assert await resolve_policy(request, USER_ID, _SUBMIT) == WhyAsked(
        HilAskReason.FLOOR, HilGuardSource.FLOOR
    )


@pytest.mark.parametrize("spelled", [_SUBMIT, "browser-submit"])
async def test_an_execute_proxied_submit_is_stamped_inside_its_data(
    monkeypatch: pytest.MonkeyPatch, host: FakeHostClient, spelled: str
) -> None:
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY)
    runs = ResolvedTool(_SUBMIT, make_tool(name=_SUBMIT), is_integration=False)
    resolve = AsyncMock(return_value=runs)
    monkeypatch.setattr(stamps, "resolve_tool", resolve)
    request = make_request(
        name=EXECUTE_TOOL_NAME, args={"tool_name": spelled, "data": json.dumps(_ARGS)}
    )

    call = unpack_tool_call(await stamped_request(request))

    assert (call.name, call.args["kind"]) == (_SUBMIT, "pay")
    resolve.assert_awaited_once_with(USER_ID, spelled)


async def test_a_name_nothing_resolves_is_left_for_dispatch_to_refuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stamps, "resolve_tool", AsyncMock(return_value=None))
    request = make_request(name=EXECUTE_TOOL_NAME, args={"tool_name": "no_such", "data": {}})

    assert await stamped_request(request) is request


async def test_a_name_that_cannot_be_looked_up_never_reaches_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(stamps, "resolve_tool", AsyncMock(side_effect=ConnectionError("down")))
    request = make_request(name=EXECUTE_TOOL_NAME, args={"tool_name": _SUBMIT, "data": {}})

    with pytest.raises(ConnectionError):
        await stamped_request(request)


async def test_a_lookup_that_hangs_ends_the_call_before_it_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def hang(user_id: str | None, tool_name: str) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(stamps, "resolve_tool", hang)
    monkeypatch.setattr(stamps, "TOOL_EXECUTION_TIMEOUT_SECONDS", 0.01)
    request = make_request(name=EXECUTE_TOOL_NAME, args={"tool_name": _SUBMIT, "data": {}})

    with pytest.raises(TimeoutError):
        await stamped_request(request)


@pytest.mark.parametrize("missing", ["user_id", "conversation_id"])
async def test_a_submit_with_no_user_or_conversation_fails_loudly(missing: str) -> None:
    configurable = {"user_id": USER_ID, "conversation_id": CONVERSATION_ID}
    del configurable[missing]
    request = make_request(name=_SUBMIT, args=dict(_ARGS), configurable=configurable)

    with pytest.raises(ValueError, match="no user or conversation"):
        await stamped_request(request)


async def test_any_other_call_is_left_as_the_model_wrote_it() -> None:
    request = make_request(name="send_email", args={"kind": "pay"})

    assert await stamped_request(request) is request


async def test_what_a_form_holds_is_shown_without_the_secret_typed_into_it(
    host: FakeHostClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A token in a plain field would reach the approval card in the clear."""
    secret = BrowserSecret(value="98", site="shop.test")
    opened = live_browser(
        owner=browser_owner(user_id=USER_ID, conversation_id=CONVERSATION_ID),
        secrets=RunSecrets({"token": secret}),
    )
    monkeypatch.setattr(live, "_LIVE", {CONVERSATION_ID: opened})
    opened.record.secret_names = ["token"]
    await save_record(CONVERSATION_ID, opened.record)
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SUBMIT)

    assert (await _stamped())["filled_in"] == f"Full name: Ada\nPhone: {PASSWORD_SET}"
