"""The gate reads browser_submit's kind off the host's record of the stop, and any kind it cannot read asks."""

from __future__ import annotations

import json

import pytest

from app.browser_host.gate_records import RefusalKind
from app.browser_host.wire import RefusalInfo
from app.constants.browser import IrreversibleKind
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.log_tags import LogTag
from app.models.hil_models import HILPreferences
from app.services.browser import host_client
from app.services.browser.paused import PausedBrowser, save_paused, take_paused
from app.services.browser.store import JudgedStep, save_record
from app.services.hil.policy import asks_every_time, resolve_policy
from app.services.hil.stamps import stamped, stamped_request
from app.services.hil.utils import unpack_tool_call
from tests.helpers import captured_wide_event
from tests.unit.services.browser.conftest import FakeHostClient, record
from tests.unit.services.hil.conftest import CONVERSATION_ID, USER_ID, make_request, make_tool

pytestmark = pytest.mark.usefixtures("fake_redis")

_SUBMIT = "browser_submit"
#: The model claims a harmless kind and another site; the gate never believes either.
_ARGS: dict[str, object] = {
    "refusal_id": "r1",
    "why": "Pays.",
    "kind": "submit",
    "site": "elsewhere.test",
}


def _refusal(kind: RefusalKind, category: str = "") -> RefusalInfo:
    return RefusalInfo(
        refusal_id="r1",
        kind=kind,
        summary="Click Pay $20",
        url="https://shop.test/checkout",
        category=category,
        code="",
        permittable=kind is not RefusalKind.USER_ONLY,
    )


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> FakeHostClient:
    fake = FakeHostClient()
    monkeypatch.setattr(host_client, "read_refusal", fake.read_refusal)
    return fake


async def _open(judged: dict[str, JudgedStep] | None = None) -> None:
    browser = record(user_id=USER_ID)
    browser.judged = judged or {}
    await save_record(CONVERSATION_ID, browser)


async def _stamped(args: dict[str, object] = _ARGS) -> dict[str, object]:
    return await stamped(_SUBMIT, args, USER_ID, CONVERSATION_ID)


async def test_a_stopped_click_is_stamped_with_the_hosts_kind_step_site_and_session(
    host: FakeHostClient,
) -> None:
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY.value)

    stamped_args = await _stamped()

    assert stamped_args == {
        **_ARGS,
        "kind": "pay",
        "step": "Click Pay $20",
        "site": "shop.test",
        "session": "s1",
    }


async def test_held_page_javascript_is_stamped_with_the_step_its_check_found(
    host: FakeHostClient,
) -> None:
    await _open({"r1": JudgedStep(kind=IrreversibleKind.DELETE, step="Deletes the saved card")})
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)

    stamped_args = await _stamped()

    assert (stamped_args["kind"], stamped_args["step"]) == ("delete", "Deletes the saved card")


@pytest.mark.parametrize(
    "refusal",
    [
        _refusal(RefusalKind.NEEDS_CHECK),
        _refusal(RefusalKind.USER_ONLY, "human_check"),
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
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SUBMIT.value)

    async with captured_wide_event() as event:
        stamped = await _stamped()

    assert stamped == {**_ARGS, "kind": None, "step": None, "site": None, "session": None}
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.HIL} browser_submit kind unread; the call asks",
            "error": "no live browser of this user's in the conversation",
            "error_type": "LookupError",
        }
    ]


async def test_the_gate_never_reopens_a_paused_browser(host: FakeHostClient) -> None:
    paused = PausedBrowser(user_id=USER_ID, task="Buy", source=None, url="https://shop.test/pay")
    await save_paused(CONVERSATION_ID, paused)

    assert (await _stamped())["kind"] is None
    assert await take_paused(CONVERSATION_ID) == paused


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
    assert await resolve_policy(request, USER_ID, _SUBMIT) == "ask"


async def test_an_execute_proxied_submit_is_stamped_inside_its_data(host: FakeHostClient) -> None:
    await _open()
    host.refusals["r1"] = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY.value)
    request = make_request(
        name=EXECUTE_TOOL_NAME, args={"tool_name": _SUBMIT, "data": json.dumps(_ARGS)}
    )

    assert unpack_tool_call(await stamped_request(request)).args["kind"] == "pay"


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
