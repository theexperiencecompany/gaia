"""Connector calls: a connect is the card, reads never ask, each write command type asks until always-allowed."""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

from pydantic import BaseModel
import pytest

from app.agents.tools.connector_tools import run_connector
from app.agents.tools.core.registry import CategoryRisk, ToolRegistry
from app.agents.tools.execute.resolver import resolve_tool
from app.constants.connectors import DEFINE_CONNECTOR_TOOL, RUN_CONNECTOR_TOOL
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.integrations import CONNECT_INTEGRATION_TOOL
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import ApprovalProposal, HILMode, HILPreferences
from app.models.integration_models import Integration
from app.services.connectors.commands import plan_call
from app.services.connectors.service import load_connector
from app.services.hil import ledger_ask
from app.services.hil.connector_risk import (
    ConnectorCall,
    UnreadableConnectorCallError,
    read_connector_call,
    replaces_connector,
)
from app.services.hil.gate import decide_tool_call
from app.services.hil.policy import (
    CallPolicy,
    PolicyAllow,
    asks_every_time,
    gated_tool_object,
    resolve_policy,
)
from app.services.hil.utils import WhyAsked, unpack_tool_call
from shared.py.approvals import HilAskReason, HilGuardSource
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors
from tests.helpers import last_await

from .conftest import GATE_MODULE, USER_ID, GateSeams, make_request

CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000001"
RISK_MODULE = "app.services.hil.connector_risk"
POLICY_MODULE = "app.services.hil.policy"
RESOLVER_MODULE = "app.agents.tools.execute.resolver"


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
    """Serve these preferences for the caller and the defaults for anyone else."""
    mine = HILPreferences(mode=mode, tool_overrides=overrides)
    return AsyncMock(side_effect=lambda user_id: mine if user_id == USER_ID else HILPreferences())


ALLOW = PolicyAllow()
CONNECTOR_ASK = WhyAsked(HilAskReason.CONNECTOR, HilGuardSource.CONNECTOR)


async def _policy(request, tool_name: str = RUN_CONNECTOR_TOOL) -> CallPolicy:
    """Decide a call the way the gate does: read its connector once, then resolve the policy."""
    connector = await read_connector_call(USER_ID, tool_name, unpack_tool_call(request).args)
    return await resolve_policy(request, USER_ID, tool_name, connector)


@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_a_read_never_asks_in_any_mode(mode: HILMode) -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)):
        assert await _policy(_call(["api", "user"])) == ALLOW


@pytest.mark.parametrize("mode", ["always_ask", "auto"])
async def test_a_write_asks_and_is_never_left_to_the_intent_judge(mode: HILMode) -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)):
        policy = await _policy(_call(["pr", "create", "-t", "x"]))

    assert policy == CONNECTOR_ASK


async def test_always_allow_covers_only_that_command_type_on_that_connector() -> None:
    allowed = {f"connector:{CONNECTOR_ID}:pr create": False}
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto", **allowed)):
        same = await _policy(_call(["pr", "create"]))
        other = await _policy(_call(["repo", "delete", "o/r"]))

    assert (same, other) == (ALLOW, CONNECTOR_ASK)


async def test_always_allow_mode_runs_a_write_unless_the_user_said_to_ask_for_that_type() -> None:
    asked = {f"connector:{CONNECTOR_ID}:pr create": True}
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_allow", **asked)):
        flagged = await _policy(_call(["pr", "create"]))
        other = await _policy(_call(["repo", "delete", "o/r"]))

    assert (flagged, other) == (WhyAsked(HilAskReason.OVERRIDE, HilGuardSource.OVERRIDE), ALLOW)


async def test_a_write_flag_turns_a_listed_read_into_an_asking_write() -> None:
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_ask")):
        policy = await _policy(_call(["api", "/repos/o/r/issues", "-X", "POST"]))

    assert policy == CONNECTOR_ASK


async def test_the_remembered_key_names_the_connector_and_command_type() -> None:
    request = _call(["pr", "create"])
    connector = await read_connector_call(
        USER_ID, RUN_CONNECTOR_TOOL, unpack_tool_call(request).args
    )

    assert connector is not None
    assert connector.key == f"connector:{CONNECTOR_ID}:pr create"


@pytest.mark.parametrize(
    "args",
    [
        {"connector_id": CONNECTOR_ID, "argv": "pr list"},
        {"connector_id": CONNECTOR_ID, "argv": ["pr", 1]},
        {"connector_id": 7, "argv": ["pr", "list"]},
        {"connector_id": CONNECTOR_ID},
        {},
        None,
    ],
)
async def test_a_call_whose_arguments_are_not_the_tools_shape_is_refused_never_let_through(
    args: dict[str, object] | None,
) -> None:
    with pytest.raises(UnreadableConnectorCallError, match="unreadable run_connector arguments: "):
        await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, args)


_LOOSE_CALLS = [
    {"timeout_seconds": "60"},
    {"timeout_seconds": 60.0},
    {"timeout_seconds": "600"},
    {"timeout_seconds": None},
    {"unknown": 1},
]


@pytest.mark.parametrize("extra", _LOOSE_CALLS, ids=str)
async def test_a_loosely_typed_write_is_read_as_dispatch_would_run_it_and_asks(
    extra: dict[str, object],
) -> None:
    data = {"connector_id": CONNECTOR_ID, "argv": ["repo", "delete", "o/r", "--yes"], **extra}
    schema = run_connector.tool_call_schema
    assert isinstance(schema, type) and issubclass(schema, BaseModel)
    run = schema.model_validate(data).model_dump(exclude_unset=True)
    call = await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, data)
    request = make_request(
        name=EXECUTE_TOOL_NAME, args={"tool_name": RUN_CONNECTOR_TOOL, "data": data}
    )

    assert call is not None and call.plan.is_write
    assert call.plan.timeout_seconds == (run.get("timeout_seconds") or 90)
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto")):
        assert await _policy(request) == CONNECTOR_ASK


@contextmanager
def _connector_tool_registered() -> Generator[None]:
    """Resolve tools for real, over a registry holding run_connector alone."""
    registry = ToolRegistry()
    registry._add_category(
        "connectors",
        tools=[run_connector],
        risk=CategoryRisk(read_tools=frozenset(), destructive_tools=set()),
    )
    with (
        patch(f"{RESOLVER_MODULE}.get_tool_registry", AsyncMock(return_value=registry)),
        patch(f"{RESOLVER_MODULE}._resolve_mcp_tool", AsyncMock(return_value=None)),
        patch(f"{GATE_MODULE}.resolve_tool", resolve_tool),
        patch(f"{GATE_MODULE}.gated_tool_object", gated_tool_object),
        patch(f"{POLICY_MODULE}.resolve_tool", resolve_tool),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto")),
    ):
        yield


async def test_a_dashed_alias_of_a_connector_write_asks_under_the_tools_own_name(
    real_gate_policy: GateSeams,
) -> None:
    # Dispatch runs run-connector as run_connector, so the gate must read it as that too.
    data = {"connector_id": CONNECTOR_ID, "argv": ["repo", "delete", "o/r"]}
    with _connector_tool_registered(), stored_connectors(_gh_doc()):
        verdict = await decide_tool_call(
            make_request(name=EXECUTE_TOOL_NAME, args={"tool_name": "run-connector", "data": data})
        )

    assert verdict is not None and str(verdict.content).startswith("PENDING")
    _, proposal = _asked(real_gate_policy)
    assert (proposal.tool_name, proposal.args) == (RUN_CONNECTOR_TOOL, data)


async def test_an_unreadable_connector_call_gets_the_schemas_correction_and_no_card(
    real_gate_policy: GateSeams,
) -> None:
    data = {"connector_id": CONNECTOR_ID, "argv": "repo delete o/r"}
    with _connector_tool_registered():
        verdict = await decide_tool_call(
            make_request(
                name=EXECUTE_TOOL_NAME, args={"tool_name": RUN_CONNECTOR_TOOL, "data": data}
            )
        )

    assert verdict is not None
    assert str(verdict.content).startswith("Invalid arguments for run_connector: ")
    real_gate_policy.ledger.register.assert_not_awaited()


async def test_an_unreadable_call_to_a_tool_that_no_longer_resolves_is_refused_by_name(
    real_gate_policy: GateSeams,
) -> None:
    gone = AsyncMock(return_value=None)
    with patch(f"{GATE_MODULE}.gated_tool_object", gone):
        verdict = await decide_tool_call(
            make_request(
                name=EXECUTE_TOOL_NAME,
                args={"tool_name": RUN_CONNECTOR_TOOL, "data": {"connector_id": CONNECTOR_ID}},
            )
        )

    assert last_await(gone).args[1:] == (USER_ID, RUN_CONNECTOR_TOOL)
    assert verdict is not None and "`run_connector`" in str(verdict.content)


async def test_a_name_that_cannot_be_resolved_is_refused_by_name() -> None:
    canonical = AsyncMock(side_effect=RuntimeError("registry down"))
    with patch(f"{GATE_MODULE}.canonical_tool_name", canonical):
        verdict = await decide_tool_call(_call(["repo", "list"]))

    canonical.assert_awaited_once_with(USER_ID, RUN_CONNECTOR_TOOL)
    assert verdict is not None and "`run_connector`" in str(verdict.content)


async def test_a_call_to_another_tool_is_not_read_even_with_a_connector_shape() -> None:
    args = {"connector_id": CONNECTOR_ID, "argv": ["pr", "create"]}

    assert await read_connector_call(USER_ID, DEFINE_CONNECTOR_TOOL, args) is None


def _real_lookup():
    return patch(f"{RISK_MODULE}.load_connector", load_connector)


async def test_a_call_is_read_against_the_users_own_connector_by_its_id() -> None:
    args = {"connector_id": CONNECTOR_ID, "argv": ["pr", "create"]}
    with _real_lookup(), stored_connectors(_gh_doc()):
        mine = await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, args)
        theirs = await read_connector_call("someone-else", RUN_CONNECTOR_TOOL, args)

    assert mine == ConnectorCall(
        connector_name="GitHub CLI",
        plan=plan_call(make_connector_spec("cli"), ["pr", "create"]),
        key=f"connector:{CONNECTOR_ID}:pr create",
        always_asks=False,
    )
    assert theirs is None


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

    assert policy == CONNECTOR_ASK


async def test_a_script_offers_no_always_allow_but_a_command_type_does() -> None:
    script = {"connector_id": CONNECTOR_ID, "argv": ["-c", "print(1)"]}
    write = {"connector_id": CONNECTOR_ID, "argv": ["pr", "create"]}
    with _script_connector():
        script_call = await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, script)
        script_always_asks = asks_every_time(RUN_CONNECTOR_TOOL, script, script_call)
    write_call = await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, write)
    write_always_asks = asks_every_time(RUN_CONNECTOR_TOOL, write, write_call)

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
        patch("app.services.hil.classification.get_tool_registry", registry),
    ):
        policy = await _policy(make_request(name=tool_name), tool_name)

    assert policy == ALLOW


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

    assert policy == CONNECTOR_ASK


def _define(spec_change: dict[str, object]):
    return make_request(
        name=DEFINE_CONNECTOR_TOOL,
        args={
            "name": "GitHub CLI",
            "description": "",
            "spec": make_connector_spec("cli", **spec_change).model_dump(mode="json"),
        },
    )


def _users_github_connector() -> AsyncMock:
    """Serve the user's own GitHub connector, and nothing for any other user or provider."""
    return AsyncMock(
        side_effect=lambda user_id, domain: (
            _gh_doc() if (user_id, domain) == (USER_ID, "github.com") else None
        )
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
            _users_github_connector(),
        ),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode)),
    ):
        changed = await _policy(_define(wider), DEFINE_CONNECTOR_TOOL)
        always = asks_every_time(DEFINE_CONNECTOR_TOOL, {}, None)

    assert (changed, always) == (
        WhyAsked(HilAskReason.REPLACES_CONNECTOR, HilGuardSource.CONNECTOR),
        True,
    )


async def test_redefining_a_connector_with_the_same_spec_or_a_new_provider_asks_nothing(
    real_registry: ToolRegistry,
) -> None:
    registry = AsyncMock(return_value=real_registry)
    with (
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_ask")),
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

    assert (same, first) == (ALLOW, ALLOW)


def _define_args(spec: dict[str, object]) -> dict[str, object]:
    return {"name": "GitHub CLI", "description": "", "spec": spec}


async def test_only_a_changed_spec_for_the_users_own_provider_replaces_a_connector() -> None:
    wider = make_connector_spec(
        "cli", allowed_hosts=["api.github.com", "uploads.github.com"]
    ).model_dump(mode="json")
    other_provider = make_connector_spec("rest").model_dump(mode="json")
    find = patch(
        f"{RISK_MODULE}.integration_repository.find_custom_connector", _users_github_connector()
    )

    with find:
        replaced = (
            await replaces_connector(USER_ID, DEFINE_CONNECTOR_TOOL, _define_args(wider)),
            await replaces_connector("someone-else", DEFINE_CONNECTOR_TOOL, _define_args(wider)),
            await replaces_connector(USER_ID, DEFINE_CONNECTOR_TOOL, _define_args(other_provider)),
            await replaces_connector(USER_ID, DEFINE_CONNECTOR_TOOL, _define_args({"kind": "cli"})),
            await replaces_connector(USER_ID, RUN_CONNECTOR_TOOL, _define_args(wider)),
            await replaces_connector(USER_ID, DEFINE_CONNECTOR_TOOL, None),
        )

    assert replaced == (True, False, False, False, False, False)


@pytest.fixture
def real_gate_policy(gate_seams: GateSeams) -> Iterator[GateSeams]:
    """Run the gate with its real policy, against the stored connector lookup."""
    with (
        patch(f"{GATE_MODULE}.resolve_policy", resolve_policy),
        patch.object(ledger_ask, "asks_every_time", asks_every_time),
        _real_lookup(),
    ):
        yield gate_seams


def _asked(seams: GateSeams) -> tuple[ApprovalRequested, ApprovalProposal]:
    """Return the request the gate logged and the ledger row it registered."""
    return last_await(seams.requested).args[2], last_await(seams.ledger.register).args[0]


async def test_the_gate_asks_for_a_connector_write_on_a_card_naming_the_connector(
    real_gate_policy: GateSeams,
) -> None:
    with (
        stored_connectors(_gh_doc()),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto")),
    ):
        blocked = await decide_tool_call(_call(["pr", "create", "--title", "Fix"]))

    requested, proposal = _asked(real_gate_policy)
    assert blocked is not None
    assert str(blocked.content).startswith("PENDING ap_abc1234567")
    assert (requested.description.headline, requested.integration_name) == (
        "Create a pr with GitHub CLI",
        "GitHub CLI",
    )
    assert requested.always_asks is False
    assert proposal.tool_key == f"connector:{CONNECTOR_ID}:pr create"


async def test_the_gate_asks_for_a_script_every_time_and_says_so_on_its_card(
    real_gate_policy: GateSeams,
) -> None:
    spec = make_connector_spec("sdk")
    with (
        stored_connectors(make_connector_doc(CONNECTOR_ID, USER_ID, spec, name="OpenAI")),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("always_allow")),
    ):
        await decide_tool_call(_call(["-c", "print(1)"]))

    requested, _ = _asked(real_gate_policy)
    assert (requested.description.headline, requested.always_asks) == (
        "Run a script with OpenAI",
        True,
    )


async def test_the_gate_runs_a_connector_write_the_user_always_allowed(
    real_gate_policy: GateSeams,
) -> None:
    allowed = {f"connector:{CONNECTOR_ID}:pr create": False}
    with (
        stored_connectors(_gh_doc()),
        patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs("auto", **allowed)),
    ):
        blocked = await decide_tool_call(_call(["pr", "create"]))

    assert blocked is None
    real_gate_policy.ledger.register.assert_not_awaited()


def _long_call(args: list[str], timeout_seconds: int):
    return make_request(
        name=EXECUTE_TOOL_NAME,
        args={
            "tool_name": RUN_CONNECTOR_TOOL,
            "data": {
                "connector_id": CONNECTOR_ID,
                "argv": args,
                "timeout_seconds": timeout_seconds,
            },
        },
    )


@pytest.mark.parametrize("mode", ["always_ask", "auto", "always_allow"])
async def test_a_call_asking_for_more_than_the_default_time_asks_every_time_even_for_a_read(
    mode: HILMode,
) -> None:
    allowed = {f"connector:{CONNECTOR_ID}:api": False}
    with patch(f"{POLICY_MODULE}.get_hil_preferences", _prefs(mode, **allowed)):
        long_read = _long_call(["api", "user"], 91)
        connector = await read_connector_call(
            USER_ID, RUN_CONNECTOR_TOOL, unpack_tool_call(long_read).args
        )

        assert await _policy(long_read) == CONNECTOR_ASK
        assert await _policy(_long_call(["api", "user"], 90)) == ALLOW
        assert connector is not None and connector.always_asks
        assert asks_every_time(RUN_CONNECTOR_TOOL, unpack_tool_call(long_read).args, connector)


@pytest.mark.parametrize("timeout", [0, 901])
async def test_a_call_whose_time_is_out_of_range_is_left_for_the_tool_to_refuse(
    timeout: int,
) -> None:
    args = {"connector_id": CONNECTOR_ID, "argv": ["api", "user"], "timeout_seconds": timeout}

    assert await read_connector_call(USER_ID, RUN_CONNECTOR_TOOL, args) is None
