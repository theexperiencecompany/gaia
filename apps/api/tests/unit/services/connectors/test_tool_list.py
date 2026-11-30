"""The sidebar's connector tool list: spec reads and the user's stored approvals, grouped by how GAIA treats them."""

from app.models.connector_models import ConnectorSpec
from app.schemas.integrations.responses import ConnectorToolEntry, ConnectorToolGroup
from app.services.connectors.tool_list import build_connector_tool_list
from tests.connector_factories import make_connector_spec

GH = make_connector_spec("cli")
RESEND = make_connector_spec("rest")
OPENAI = make_connector_spec("sdk")


def _build(
    spec: ConnectorSpec, overrides: dict[str, bool] | None = None, *, trusted: bool = True
) -> list[ConnectorToolEntry]:
    return build_connector_tool_list("c1", "Connector", spec, overrides or {}, trusted=trusted)


def _names(entries: list[ConnectorToolEntry], group: ConnectorToolGroup) -> list[str]:
    return [entry.name for entry in entries if entry.group == group]


def test_a_cli_lists_its_spec_reads_as_running_freely() -> None:
    entries = _build(GH)

    assert _names(entries, ConnectorToolGroup.RUNS_FREELY) == GH.risk.read_commands
    assert all(entry.approval_key is None for entry in entries)


def test_a_stored_approval_lists_its_command_under_the_choice_made() -> None:
    entries = _build(GH, {"connector:c1:pr create": False, "connector:c1:issue close": True})

    allowed = [e for e in entries if e.group == ConnectorToolGroup.ALWAYS_ALLOWED]
    asks = [e for e in entries if e.group == ConnectorToolGroup.ASKS_FIRST]
    assert [(e.name, e.command, e.approval_key) for e in allowed] == [
        ("Create pr", "pr create", "connector:c1:pr create")
    ]
    assert [(e.name, e.command, e.approval_key) for e in asks] == [
        ("Close issue", "issue close", "connector:c1:issue close")
    ]


def test_another_connectors_approvals_are_not_listed() -> None:
    entries = _build(GH, {"connector:other:pr create": False, "mcp:c1:tool": False})

    assert not _names(entries, ConnectorToolGroup.ALWAYS_ALLOWED)


def test_an_untrusted_spec_reads_ask_first() -> None:
    entries = _build(GH, trusted=False)

    assert not _names(entries, ConnectorToolGroup.RUNS_FREELY)
    assert _names(entries, ConnectorToolGroup.ASKS_FIRST) == GH.risk.read_commands


def test_a_rest_connector_lists_reads_and_the_endpoints_approved() -> None:
    entries = _build(RESEND, {"connector:c1:POST /emails": False})

    assert _names(entries, ConnectorToolGroup.RUNS_FREELY) == ["Read any of your data"]
    allowed = [e for e in entries if e.group == ConnectorToolGroup.ALWAYS_ALLOWED]
    assert [(e.name, e.command) for e in allowed] == [("Create emails", "POST /emails")]


def test_an_sdk_is_one_row_that_always_asks_first() -> None:
    entries = _build(OPENAI, {"connector:c1:script": False})

    assert [(e.name, e.group, e.approval_key) for e in entries] == [
        ("Runs scripts with Connector", ConnectorToolGroup.ASKS_FIRST, None)
    ]


def test_alias_spellings_of_one_read_show_as_one_chip_with_both_in_the_tooltip() -> None:
    spec = make_connector_spec(
        "cli", risk={"read_commands": ["ls", "list", "project ls", "project list", "api"]}
    )

    entries = _build(spec)

    assert [(e.name, e.command) for e in entries] == [
        ("list", "ls, list"),
        ("project list", "project ls, project list"),
        ("api", None),
    ]


def test_an_approval_for_a_read_command_a_flag_made_a_write_is_worded_by_its_http_verb() -> None:
    entries = _build(
        GH,
        {
            "connector:c1:api -X DELETE": False,
            "connector:c1:api --method PUT": True,
            "connector:c1:repo api -X PATCH": True,
        },
    )

    assert [(e.name, e.command) for e in entries if e.approval_key] == [
        ("Delete via api", "api -X DELETE"),
        ("Update via api", "api --method PUT"),
        ("Update via repo api", "repo api -X PATCH"),
    ]


def test_an_approval_that_is_only_a_flag_is_shown_as_it_was_stored() -> None:
    entries = _build(GH, {"connector:c1:-X": False})

    assert [e.name for e in entries if e.approval_key] == ["-X"]


def test_a_rest_approval_is_worded_from_the_first_slash_on() -> None:
    entries = _build(RESEND, {"connector:c1:DELETE /domains /extra": True})

    assert [e.name for e in entries if e.approval_key] == ["Delete domains /extra"]


def test_a_bare_http_verb_approval_is_worded_like_any_one_word_command() -> None:
    entries = _build(RESEND, {"connector:c1:POST": False, "connector:c1:DELETE /emails/1": True})

    assert [e.name for e in entries if e.approval_key] == ["Post", "Delete emails/1"]


def test_a_read_listed_only_by_its_alias_keeps_that_spelling() -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["ls"]})

    assert [(e.name, e.command) for e in _build(spec)] == [("ls", None)]
