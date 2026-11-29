"""Connector calls: a connect is the card, reads never ask, each write command type asks until always-allowed."""

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.tools.core.registry import ToolRegistry
from app.constants.connectors import DEFINE_CONNECTOR_TOOL, RUN_CONNECTOR_TOOL
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.integrations import CONNECT_INTEGRATION_TOOL
from app.models.hil_models import ApprovalDescription, HILMode, HILPreferences
from app.models.integration_models import Integration
from app.services.connectors.commands import plan_call
from app.services.hil.connector_describe import describe_connector_call
from app.services.hil.connector_risk import read_connector_call
from app.services.hil.policy import (
    GatingPolicy,
    asks_every_time,
    gated_tool_key,
    resolve_policy,
)
from app.services.hil.utils import unpack_tool_call
from tests.connector_factories import ConnectorPreset, make_connector_doc, make_connector_spec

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


async def _policy(request, tool_name: str = RUN_CONNECTOR_TOOL) -> GatingPolicy:
    """Decide a call the way the gate does: read its connector once, then resolve the policy."""
    connector = await read_connector_call(USER_ID, tool_name, unpack_tool_call(request).args)
    return await resolve_policy(request, USER_ID, tool_name, connector)


@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_a_read_never_asks_in_any_mode(mode: HILMode) -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)):
        assert await _policy(_call(["api", "user"])) == "allow"


@pytest.mark.parametrize("mode", ["always_ask", "auto"])
async def test_a_write_asks_and_is_never_left_to_the_intent_judge(mode: HILMode) -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)):
        policy = await _policy(_call(["pr", "create", "-t", "x"]))

    assert policy == "ask"


async def test_always_allow_covers_only_that_command_type_on_that_connector() -> None:
    allowed = {f"connector:{CONNECTOR_ID}:pr create": False}
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto", **allowed)):
        same = await _policy(_call(["pr", "create"]))
        other = await _policy(_call(["repo", "delete", "o/r"]))

    assert (same, other) == ("allow", "ask")


async def test_a_write_flag_turns_a_listed_read_into_an_asking_write() -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_ask")):
        policy = await _policy(_call(["api", "/repos/o/r/issues", "-X", "POST"]))

    assert policy == "ask"


async def test_the_remembered_key_names_the_connector_and_command_type() -> None:
    request = _call(["pr", "create"])
    connector = await read_connector_call(
        USER_ID, RUN_CONNECTOR_TOOL, unpack_tool_call(request).args
    )
    key = await gated_tool_key(request, USER_ID, RUN_CONNECTOR_TOOL, connector)

    assert key == f"connector:{CONNECTOR_ID}:pr create"


@pytest.mark.parametrize(
    "args",
    [
        {"connector_id": CONNECTOR_ID, "argv": "pr list"},
        {"connector_id": CONNECTOR_ID, "argv": ["pr", 1]},
        {"connector_id": 7, "argv": ["pr", "list"]},
        {"connector_id": CONNECTOR_ID},
    ],
)
async def test_a_call_whose_arguments_are_not_the_tools_shape_is_not_read(
    args: dict[str, object],
) -> None:
    assert await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, args) is None


def _describe(
    argv: list[str], connector: str = "Resend", kind: ConnectorPreset = "rest"
) -> ApprovalDescription:
    return describe_connector_call(plan_call(make_connector_spec(kind), argv), connector)


def _shown(description: ApprovalDescription) -> dict[str, str]:
    return {d.label: d.value for d in description.details if not d.expandable}


def _hidden(description: ApprovalDescription) -> dict[str, str]:
    return {d.label: d.value for d in description.details if d.expandable}


def test_the_approval_card_says_what_a_rest_write_does_in_plain_words() -> None:
    body = json.dumps(
        {
            "from": "ops@acme.dev",
            "to": ["team@acme.dev"],
            "subject": "Launch",
            "html": "<p>" + "We ship on Monday. " * 10 + "</p>",
        }
    )

    description = _describe(["POST", "/emails", "--json", body])

    assert description.headline == "Send an email with Resend"
    assert description.question == "OK to send an email with Resend?"
    assert _shown(description) == {
        "From": "ops@acme.dev",
        "To": "team@acme.dev",
        "Subject": "Launch",
    }
    assert _hidden(description)["Command"].startswith("POST /emails --json")


def test_a_rest_create_and_delete_name_the_thing_they_change() -> None:
    created = _describe(["POST", "/audiences", "--json", '{"name": "Launch list"}'])
    deleted = _describe(["DELETE", "/audiences/78261eea-8f8b-4381-83c6-79fa7120f1cf"])

    assert created.headline == "Create an audience with Resend"
    assert _shown(created) == {"Name": "Launch list"}
    assert deleted.headline == "Delete an audience with Resend"
    assert _shown(deleted) == {"Audience": "78261eea-8f8b-4381-83c6-79fa7120f1cf"}


def test_a_cli_write_reads_its_subcommand_as_a_verb_and_its_flags_as_facts() -> None:
    description = _describe(
        ["pr", "create", "--title", "Fix login", "--base=main", "--draft"], "GitHub CLI", "cli"
    )

    assert description.headline == "Create a pr with GitHub CLI"
    assert _shown(description) == {"Title": "Fix login", "Base": "main"}
    assert _hidden(description)["Command"] == "gh pr create --title Fix login --base=main --draft"


def test_an_sdk_script_is_a_script_with_its_code_behind_the_toggle() -> None:
    description = _describe(
        ["-c", "import stripe; print(stripe.Refund.list())"], "Stripe SDK", "sdk"
    )

    assert description.headline == "Run a script with Stripe SDK"
    assert _shown(description) == {}
    assert _hidden(description) == {"Script": "import stripe; print(stripe.Refund.list())"}


def test_a_short_message_body_still_sits_behind_the_toggle() -> None:
    body = json.dumps({"html": "<p>Hi</p>", "subject": "Launch"})

    description = _describe(["POST", "/emails", "--json", body])

    assert _shown(description) == {"Subject": "Launch"}
    assert _hidden(description)["Message"] == "<p>Hi</p>"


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
        policy = await _policy(_call(["-c", "print(1)"]))

    assert policy == "ask"


async def test_a_script_offers_no_always_allow_but_a_command_type_does() -> None:
    script = {"connector_id": CONNECTOR_ID, "argv": ["-c", "print(1)"]}
    write = {"connector_id": CONNECTOR_ID, "argv": ["pr", "create"]}
    with _script_connector():
        script_call = await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, script)
        script_always_asks = await asks_every_time(RUN_CONNECTOR_TOOL, script, script_call)
    write_call = await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, write)
    write_always_asks = await asks_every_time(RUN_CONNECTOR_TOOL, write, write_call)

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
        policy = await _policy(make_request(name=tool_name), tool_name)

    assert policy == "allow"


@pytest.mark.parametrize("mode", ["always_ask", "auto"])
async def test_a_read_the_publisher_listed_still_asks_on_someone_elses_connector(
    mode: HILMode,
) -> None:
    published = make_connector_doc(
        CONNECTOR_ID, "the-publisher", make_connector_spec("cli"), name="GitHub CLI"
    )
    with (
        patch(
            f"{RISK_MODULE}.load_connector",
            AsyncMock(return_value=(published, published.connector_config)),
        ),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)),
    ):
        policy = await _policy(_call(["repo", "list"]))

    assert policy == "ask"


def test_the_exact_command_is_code_and_the_card_shows_no_raw_arguments_beside_it() -> None:
    description = _describe(["pr", "create", "--title", "Fix"], "GitHub CLI", "cli")

    [command] = [detail for detail in description.details if detail.label == "Command"]
    assert command.code
    assert command.value == "gh pr create --title Fix"
    assert description.covers_call


def test_an_id_the_person_deciding_cannot_read_is_left_off_the_card() -> None:
    body = json.dumps({"name": "Launch list", "audience_id": "78261eea", "workspace-id": "w1"})

    rest = _describe(["POST", "/audiences", "--json", body])
    cli = _describe(["pr", "create", "--title", "Fix", "--repo-id", "991"], "GitHub CLI", "cli")

    assert _shown(rest) == {"Name": "Launch list"}
    assert _shown(cli) == {"Title": "Fix"}


def _define(spec_change: dict[str, object]):
    return make_request(
        name=DEFINE_CONNECTOR_TOOL,
        args={
            "name": "GitHub CLI",
            "description": "",
            "spec": make_connector_spec("cli", **spec_change).model_dump(mode="json"),
        },
    )


@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_redefining_a_connector_asks_before_it_replaces_the_one_users_approved(
    mode: HILMode,
) -> None:
    wider: dict[str, object] = {
        "allowed_hosts": ["api.github.com", "github.com", "uploads.github.com"]
    }
    with (
        patch(
            f"{RISK_MODULE}.integration_repository.find_custom_connector",
            AsyncMock(return_value=_gh_doc()),
        ),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)),
    ):
        changed = await _policy(_define(wider), DEFINE_CONNECTOR_TOOL)
        always = await asks_every_time(DEFINE_CONNECTOR_TOOL, {}, None)

    assert (changed, always) == ("ask", True)


async def test_redefining_a_connector_with_the_same_spec_or_a_new_provider_asks_nothing(
    real_registry: ToolRegistry,
) -> None:
    registry = AsyncMock(return_value=real_registry)
    with (
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_ask")),
        patch(f"{POLICY_MODULE}.get_tool_registry", registry),
        patch("app.services.hil.classification.get_tool_registry", registry),
    ):
        with patch(
            f"{RISK_MODULE}.integration_repository.find_custom_connector",
            AsyncMock(return_value=_gh_doc()),
        ):
            same = await _policy(_define({}), DEFINE_CONNECTOR_TOOL)
        with patch(
            f"{RISK_MODULE}.integration_repository.find_custom_connector",
            AsyncMock(return_value=None),
        ):
            first = await _policy(_define({}), DEFINE_CONNECTOR_TOOL)

    assert (same, first) == ("allow", "allow")
