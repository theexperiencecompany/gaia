"""The sidebar's connector list: the author's own names, grouped by what the gate does with each call."""

import pytest

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.models.connector_models import ConnectorSpec, RestConnectorSpec, SdkConnectorSpec
from app.models.oauth_models import OAuthIntegration
from app.schemas.integrations.responses import ConnectorToolEntry, ConnectorToolGroup
from app.services.connectors.commands import plan_action
from app.services.connectors.tool_list import build_connector_tool_list
from tests.connector_factories import ConnectorPreset, make_connector_spec

FREE = ConnectorToolGroup.RUNS_FREELY
ASKS = ConnectorToolGroup.ASKS_FIRST
ALLOWED = ConnectorToolGroup.ALWAYS_ALLOWED


def _spec(kind: ConnectorPreset, *actions: tuple[str, str]) -> ConnectorSpec:
    return make_connector_spec(
        kind, actions=[{"label": label, "call": call} for label, call in actions]
    )


GH = _spec("cli", ("Open a pull request", "pr create"), ("Repositories", "repo list"))
RESEND = _spec("rest", ("Send an email", "POST /emails"), ("Domains", "GET /domains"))


def _build(
    spec: ConnectorSpec, overrides: dict[str, bool] | None = None, *, trusted: bool = True
) -> list[ConnectorToolEntry]:
    return build_connector_tool_list("c1", spec, overrides or {}, trusted=trusted)


@pytest.mark.parametrize(
    ("spec", "read", "change"),
    [
        (GH, ("Repositories", "repo list"), ("Open a pull request", "pr create")),
        (RESEND, ("Domains", "GET /domains"), ("Send an email", "POST /emails")),
    ],
)
def test_reads_come_first_and_each_group_says_there_is_more(
    spec: ConnectorSpec, read: tuple[str, str], change: tuple[str, str]
) -> None:
    assert [(e.name, e.command, e.group) for e in _build(spec)] == [
        (*read, FREE),
        ("Anything else it can read", None, FREE),
        (*change, ASKS),
        ("Anything else that makes a change", None, ASKS),
    ]


@pytest.mark.parametrize(
    "spec",
    [_spec("rest", ("Just looking", "DELETE /domains")), _spec("cli", ("Just looking", "repo rm"))],
)
def test_a_label_never_decides_whether_a_call_asks(spec: ConnectorSpec) -> None:
    [row] = [entry for entry in _build(spec) if entry.name == "Just looking"]

    assert row.group == ASKS


def test_a_cli_action_may_be_written_with_its_executable() -> None:
    [row, *_] = _build(_spec("cli", ("Repositories", "gh repo list")))

    assert (row.name, row.group) == ("Repositories", FREE)


def test_a_clis_reads_someone_else_listed_ask_first() -> None:
    entries = _build(GH, trusted=False)

    assert [(e.name, e.group) for e in entries] == [
        ("Open a pull request", ASKS),
        ("Repositories", ASKS),
        ("Anything else that makes a change", ASKS),
    ]


def test_an_apis_reads_run_freely_whoever_wrote_it() -> None:
    assert _build(RESEND, trusted=False) == _build(RESEND)


def test_a_remembered_choice_takes_the_actions_name_and_its_place() -> None:
    entries = _build(RESEND, {"connector:c1:POST /emails": False})

    assert [(e.name, e.group, e.command, e.approval_key) for e in entries if e.group != FREE] == [
        ("Send an email", ALLOWED, "POST /emails", "connector:c1:POST /emails"),
        ("Anything else that makes a change", ASKS, None, None),
    ]


def test_a_choice_to_be_asked_every_time_is_listed_as_asking() -> None:
    entries = _build(GH, {"connector:c1:pr create": True})

    assert [(e.name, e.group, e.approval_key) for e in entries if e.approval_key] == [
        ("Open a pull request", ASKS, "connector:c1:pr create")
    ]


def test_a_choice_covering_several_actions_or_none_shows_what_it_covers() -> None:
    spec = _spec(
        "rest",
        ("Pause one", "POST /campaigns/{id}/pause"),
        ("Resume one", "POST /campaigns/{key}/pause"),
    )

    entries = _build(
        spec, {"connector:c1:POST /campaigns/{id}/pause": False, "connector:c1:DELETE /tags": False}
    )

    assert [e.name for e in entries if e.group == ALLOWED] == [
        "POST /campaigns/{id}/pause",
        "DELETE /tags",
    ]
    assert {"Pause one", "Resume one"} <= {e.name for e in entries if e.group == ASKS}


def test_another_connectors_choices_are_not_listed() -> None:
    entries = _build(GH, {"connector:other:pr create": False, "mcp:c1:tool": False})

    assert not [e for e in entries if e.approval_key]


def test_an_sdks_actions_all_ask_first() -> None:
    entries = _build(_spec("sdk", ("Create an image", "images.generate")))

    assert [(e.name, e.group, e.command) for e in entries] == [
        ("Create an image", ASKS, "images.generate")
    ]


_SHIPPED = pytest.mark.parametrize(
    "integration", CONNECTOR_CATALOG, ids=lambda integration: integration.id
)


@_SHIPPED
def test_every_shipped_action_is_a_call_its_connector_can_run(
    integration: OAuthIntegration,
) -> None:
    spec = integration.connector_config
    assert spec is not None
    labels = [action.label for action in spec.actions]
    assert len(labels) == len(set(labels)) >= 3
    for action in spec.actions:
        writes = plan_action(spec, action).writes
        if isinstance(spec, SdkConnectorSpec):
            assert writes
        if isinstance(spec, RestConnectorSpec):
            assert writes is not action.call.startswith("GET ")
