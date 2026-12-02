"""Tests for the custom Browser-Use actions — registration, defaults, and the exact reason/category values handed to the takeover seam."""

import re

from browser_use.tools.registry.views import ActionModel
from pydantic import ValidationError
import pytest

from app.constants.browser import (
    BROWSER_CAPTCHA_SKIP_SOURCE,
    EngineSwitchReason,
    HandoffMode,
    SensitiveCategory,
)
from app.schemas.browser import HandoffRequest
from app.services.browser.browser_use_session import GaiaBrowserSession
from app.services.browser.tools import TakeoverFn, build_browser_tools
from app.utils.sites import UserSites

#: The task names shop.test; nothing else is the user's.
SITES = UserSites("buy the red shoes on www.shop.test", None, ())


class _FakeTakeover:
    """Records every call to the takeover seam and returns a canned result."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, SensitiveCategory]] = []
        self.modes: list[HandoffMode] = []

    async def __call__(self, ask: HandoffRequest) -> str:
        self.calls.append((ask.reason, ask.category))
        self.modes.append(ask.mode)
        return f"resolved:{ask.reason}:{ask.category.value}"


async def _no_lookup(reason: str, field: str) -> str:
    raise AssertionError(f"looked up {field!r}")


async def _no_fill(fields: list[str]) -> str | None:
    raise AssertionError(f"filled {fields!r}")


class _FakeLookup:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, reason: str, field: str) -> str:
        self.calls.append((reason, field))
        return f"looked up {field}"


def _get_action(tools, name: str):
    return tools.registry.registry.actions[name]


class _Session:
    """The browser session an action reads the current page from."""

    def __init__(self, url: str) -> None:
        self._url = url

    async def get_current_page_url(self) -> str:
        return self._url


async def _call_action(tools, name: str, page: str = "https://shop.test/p", **kwargs) -> str:
    action = _get_action(tools, name)
    params = action.param_model(**kwargs)
    return await action.function(params=params, browser_session=_Session(page))


def test_registers_takeover_action_only_when_captcha_disabled() -> None:
    takeover: TakeoverFn = _FakeTakeover()

    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    actions = tools.registry.registry.actions
    assert "request_human_takeover" in actions
    assert "solve_captcha_with_help" not in actions


def test_registers_both_actions_when_captcha_enabled() -> None:
    takeover: TakeoverFn = _FakeTakeover()

    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=True,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    actions = tools.registry.registry.actions
    assert "request_human_takeover" in actions
    assert "solve_captcha_with_help" in actions


@pytest.mark.parametrize("arguments", [{}, {"category": "shipping"}])
def test_a_takeover_needs_one_of_the_known_categories(arguments: dict[str, str]) -> None:
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=_FakeTakeover(),
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    with pytest.raises(ValidationError):
        _get_action(tools, "request_human_takeover").param_model(
            reason="Confirm the order", **arguments
        )


async def test_takeover_passes_explicit_category_through_unchanged() -> None:
    takeover = _FakeTakeover()

    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    result = await _call_action(
        tools, "request_human_takeover", reason="Enter your card number", category="payment"
    )

    assert takeover.calls == [("Enter your card number", "payment")]
    assert result == "resolved:Enter your card number:payment"


def test_the_model_is_never_offered_none_as_a_takeover_category() -> None:
    """Regression: a sign-in wall was handed off as none, so the user's login was never saved."""
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=_FakeTakeover(),
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )
    schema = _get_action(tools, "request_human_takeover").param_model.model_json_schema()
    offered = {value for definition in schema["$defs"].values() for value in definition["enum"]}

    assert offered == {"payment", "sign_in", "irreversible", "missing_value"}


@pytest.mark.parametrize(
    ("kind", "category"),
    [
        ("sign_in", SensitiveCategory.CREDENTIALS),
        ("irreversible", SensitiveCategory.IRREVERSIBLE),
    ],
)
async def test_a_takeover_reaches_the_handoff_as_its_sensitive_category(
    kind: str, category: SensitiveCategory
) -> None:
    takeover = _FakeTakeover()
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    await _call_action(tools, "request_human_takeover", reason="Sign in to claim.", category=kind)

    assert takeover.calls == [("Sign in to claim.", category)]


async def test_takeover_propagates_cancellation_from_seam() -> None:
    class _Cancelled(Exception):
        pass

    async def raising_takeover(ask: HandoffRequest) -> str:
        raise _Cancelled("user cancelled")

    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=raising_takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    with pytest.raises(_Cancelled):
        await _call_action(
            tools, "request_human_takeover", reason="Confirm the purchase", category="irreversible"
        )


async def test_captcha_action_hands_the_page_over_with_no_category() -> None:
    takeover = _FakeTakeover()

    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=True,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    result = await _call_action(
        tools, "solve_captcha_with_help", challenge="Select all squares with motorcycles"
    )

    assert takeover.calls == [("Select all squares with motorcycles", "none")]
    assert takeover.modes == [HandoffMode.TAKE_OVER]
    assert result == "resolved:Select all squares with motorcycles:none"


@pytest.mark.parametrize(
    ("page", "host"), [("https://ads.test/x", "ads.test"), ("about:blank", "about:blank")]
)
async def test_a_captcha_on_a_site_the_user_never_named_is_skipped_without_asking_anyone(
    page: str, host: str
) -> None:
    takeover, switch = _FakeTakeover(), _FakeSwitch()
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=True,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
        handle_engine_switch=switch,
    )

    result = await _call_action(tools, "solve_captcha_with_help", page=page, challenge="Solve it")

    assert result == BROWSER_CAPTCHA_SKIP_SOURCE.format(host=host)
    assert (takeover.calls, switch.calls) == ([], [])


async def test_a_captcha_on_the_fast_engine_is_tried_in_the_full_browser_before_the_user() -> None:
    """Bing's bot check stopped the fast browser only, and the user was asked to pass it."""
    takeover = _FakeTakeover()
    switch = _FakeSwitch()
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=True,
        handle_takeover=takeover,
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
        handle_engine_switch=switch,
    )

    result = await _call_action(tools, "solve_captcha_with_help", challenge="Solve the check")

    assert (switch.calls, result) == ([EngineSwitchReason.BOT_CHALLENGE], "moving")
    assert takeover.calls == []


class _FakeSwitch:
    """Records every move to the full browser the agent asks for."""

    def __init__(self) -> None:
        self.calls: list[EngineSwitchReason] = []

    async def __call__(self, category: EngineSwitchReason) -> str:
        self.calls.append(category)
        return "moving"


def test_a_run_on_chrome_is_never_offered_the_full_browser() -> None:
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=_FakeTakeover(),
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    assert "continue_in_full_browser" not in tools.registry.registry.actions


async def test_a_run_on_the_fast_engine_can_move_to_the_full_browser_naming_why() -> None:
    switch = _FakeSwitch()
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=_FakeTakeover(),
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
        handle_engine_switch=switch,
    )

    result = await _call_action(tools, "continue_in_full_browser", category="stays_empty")

    assert (switch.calls, result) == ([EngineSwitchReason.STAYS_EMPTY], "moving")
    with pytest.raises(ValueError):
        _get_action(tools, "continue_in_full_browser").param_model(category="the site is down")


async def test_a_missing_value_goes_to_the_lookup_with_its_field() -> None:
    takeover, lookup = _FakeTakeover(), _FakeLookup()
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=takeover,
        handle_missing_value=lookup,
        handle_required_fields=_no_fill,
    )

    answer = await _call_action(
        tools,
        "request_human_takeover",
        reason="Enter your profile URL.",
        category="missing_value",
        field="GitHub URL",
    )

    assert answer == "looked up GitHub URL"
    assert lookup.calls == [("Enter your profile URL.", "GitHub URL")]
    assert takeover.calls == []


def test_a_missing_value_takeover_must_name_its_field() -> None:
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=_FakeTakeover(),
        handle_missing_value=_no_lookup,
        handle_required_fields=_no_fill,
    )

    with pytest.raises(
        ValidationError,
        match=re.escape(
            "Value error, a missing_value takeover names the missing field in `field` ["
        ),
    ):
        _get_action(tools, "request_human_takeover").param_model(
            reason="Enter your profile URL.", category="missing_value"
        )


class _DoneStep(ActionModel):
    """An agent step that names Browser-Use's done action."""

    done: dict[str, object] | None = None


async def test_a_done_over_empty_required_fields_reaches_the_runs_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handled: list[list[str]] = []

    async def _fill(fields: list[str]) -> str | None:
        handled.append(fields)
        return "looked them up"

    async def _empty(self: GaiaBrowserSession) -> list[str]:
        return ["Phone"]

    monkeypatch.setattr(GaiaBrowserSession, "empty_required_fields", _empty)
    tools = build_browser_tools(
        user_sites=SITES,
        solve_captcha=False,
        handle_takeover=_FakeTakeover(),
        handle_missing_value=_no_lookup,
        handle_required_fields=_fill,
    )
    page = GaiaBrowserSession(cdp_url="ws://host.test/x", user_id=None, fortress=False)
    done = _DoneStep(done={"text": "Filled.", "success": True})

    result = await tools.act(action=done, browser_session=page)

    assert handled == [["Phone"]]
    assert result.error == "looked them up"
