"""Connector calls: a connect is the card, reads never ask, each write command type asks until always-allowed."""

from unittest.mock import AsyncMock, patch

import pytest

from app.agents.tools.core.registry import ToolRegistry
from app.constants.connectors import DEFINE_CONNECTOR_TOOL, RUN_CONNECTOR_TOOL
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.integrations import CONNECT_INTEGRATION_TOOL
from app.models.hil_models import HILMode, HILPreferences
from app.models.integration_models import Integration
from app.services.hil.describe import describe_call
from app.services.hil.policy import asks_every_time, gated_tool_key, resolve_policy
from app.services.hil.when import UserClock
from app.utils.timezone import Timezone
from tests.factories import make_connector_doc, make_connector_spec

from .conftest import USER_ID, make_request

CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000001"
RISK_MODULE = "app.services.hil.connector_risk"
POLICY_MODULE = "app.services.hil.policy"


def _gh_doc() -> Integration:
    return make_connector_doc(CONNECTOR_ID, USER_ID, make_connector_spec("cli"), name="GitHub CLI")


def _call(args: list[str]):
    return make_request(
        name=EXECUTE_TOOL_NAME,
        args={
            "tool_name": RUN_CONNECTOR_TOOL,
            "data": {"connector_id": CONNECTOR_ID, "argv": args},
        },
    )


@pytest.fixture(autouse=True)
def _connector_exists():
    with (
        patch(
            f"{RISK_MODULE}.load_connector",
            AsyncMock(return_value=(_gh_doc(), make_connector_spec("cli"))),
        ),
        patch(f"{POLICY_MODULE}.log"),
    ):
        yield


def _prefs(mode: HILMode, **overrides: bool) -> AsyncMock:
    return AsyncMock(return_value=HILPreferences(mode=mode, tool_overrides=overrides))


@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_a_read_never_asks_in_any_mode(mode: HILMode) -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)):
        assert await resolve_policy(_call(["api", "user"]), USER_ID, RUN_CONNECTOR_TOOL) == "allow"


@pytest.mark.parametrize("mode", ["always_ask", "auto"])
async def test_a_write_asks_and_is_never_left_to_the_intent_judge(mode: HILMode) -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)):
        policy = await resolve_policy(
            _call(["pr", "create", "-t", "x"]), USER_ID, RUN_CONNECTOR_TOOL
        )

    assert policy == "ask"


async def test_always_allow_covers_only_that_command_type_on_that_connector() -> None:
    allowed = {f"connector:{CONNECTOR_ID}:pr create": False}
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto", **allowed)):
        same = await resolve_policy(_call(["pr", "create"]), USER_ID, RUN_CONNECTOR_TOOL)
        other = await resolve_policy(_call(["repo", "delete", "o/r"]), USER_ID, RUN_CONNECTOR_TOOL)

    assert (same, other) == ("allow", "ask")


async def test_a_write_flag_turns_a_listed_read_into_an_asking_write() -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_ask")):
        policy = await resolve_policy(
            _call(["api", "/repos/o/r/issues", "-X", "POST"]), USER_ID, RUN_CONNECTOR_TOOL
        )

    assert policy == "ask"


async def test_the_remembered_key_names_the_connector_and_command_type() -> None:
    key = await gated_tool_key(_call(["pr", "create"]), USER_ID, RUN_CONNECTOR_TOOL)

    assert key == f"connector:{CONNECTOR_ID}:pr create"


def test_the_approval_card_names_the_command_and_the_connector() -> None:
    description = describe_call(
        RUN_CONNECTOR_TOOL,
        {"connector_id": CONNECTOR_ID, "argv": ["POST", "/audiences", "--json", "{}"]},
        "Resend",
        clock=UserClock.current(Timezone.parse("UTC")),
    )

    assert description.headline == "Run POST /audiences --json {} on Resend"
    assert description.question.endswith("run POST /audiences --json {} on Resend?")


def _script_connector():
    spec = make_connector_spec("sdk")
    doc = make_connector_doc(CONNECTOR_ID, USER_ID, spec, name="OpenAI")
    return patch(f"{RISK_MODULE}.load_connector", AsyncMock(return_value=(doc, spec)))


@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_a_script_asks_every_time_even_after_always_allow(mode: HILMode) -> None:
    allowed = {f"connector:{CONNECTOR_ID}:script": False}
    with (
        _script_connector(),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode, **allowed)),
    ):
        policy = await resolve_policy(_call(["-c", "print(1)"]), USER_ID, RUN_CONNECTOR_TOOL)

    assert policy == "ask"


async def test_a_script_offers_no_always_allow_but_a_command_type_does() -> None:
    script = {"connector_id": CONNECTOR_ID, "argv": ["-c", "print(1)"]}
    write = {"connector_id": CONNECTOR_ID, "argv": ["pr", "create"]}
    with _script_connector():
        script_always_asks = await asks_every_time(USER_ID, RUN_CONNECTOR_TOOL, script)
    write_always_asks = await asks_every_time(USER_ID, RUN_CONNECTOR_TOOL, write)

    assert (script_always_asks, write_always_asks) == (True, False)


@pytest.fixture(scope="module")
def real_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry._initialize_categories()
    return registry


@pytest.mark.parametrize("tool_name", [CONNECT_INTEGRATION_TOOL, DEFINE_CONNECTOR_TOOL])
@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_a_connect_goes_straight_to_the_card_which_is_the_users_consent(
    real_registry: ToolRegistry, tool_name: str, mode: HILMode
) -> None:
    registry = AsyncMock(return_value=real_registry)
    with (
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)),
        patch(f"{POLICY_MODULE}.get_tool_registry", registry),
        patch("app.services.hil.classification.get_tool_registry", registry),
    ):
        policy = await resolve_policy(make_request(name=tool_name), USER_ID, tool_name)

    assert policy == "allow"
