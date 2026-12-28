"""The approval card a connector call shows: what it does in plain words, the facts that matter, the exact call last."""

import json

import pytest

from app.models.hil_models import ApprovalDescription
from app.services.connectors.commands import plan_call
from app.services.hil.connector_describe import describe_connector_call
from tests.connector_factories import ConnectorPreset, make_connector_spec

Card = list[tuple[str, str, bool]]


def _describe(
    argv: list[str], connector: str = "Resend", kind: ConnectorPreset = "rest"
) -> ApprovalDescription:
    return describe_connector_call(plan_call(make_connector_spec(kind), argv), connector)


def _shown(description: ApprovalDescription) -> dict[str, str]:
    return {d.label: d.value for d in description.details if not d.expandable}


def _hidden(description: ApprovalDescription) -> dict[str, str]:
    return {d.label: d.value for d in description.details if d.expandable}


def _facts(description: ApprovalDescription) -> Card:
    """Every detail but the exact call, as label, value and whether it sits behind the toggle."""
    return [
        (d.label, d.value, d.expandable)
        for d in description.details
        if d.label not in ("Command", "Script")
    ]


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


@pytest.mark.parametrize(
    ("argv", "script"),
    [
        (["-e", "const a = 1;", "console.log(a)"], "const a = 1; console.log(a)"),
        (["report.py", "--month", "11"], "report.py --month 11"),
    ],
)
def test_a_script_shows_its_code_without_the_inline_flag_and_a_file_run_whole(
    argv: list[str], script: str
) -> None:
    assert _hidden(_describe(argv, "Stripe SDK", "sdk")) == {"Script": script}


def test_an_empty_script_call_shows_no_code_and_does_not_cover_the_call() -> None:
    description = _describe([], "Stripe SDK", "sdk")

    assert (description.details, description.covers_call) == ([], False)


def test_a_short_message_body_still_sits_behind_the_toggle() -> None:
    body = json.dumps({"html": "<p>Hi</p>", "subject": "Launch"})

    description = _describe(["POST", "/emails", "--json", body])

    assert _shown(description) == {"Subject": "Launch"}
    assert _hidden(description)["Message"] == "<p>Hi</p>"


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


@pytest.mark.parametrize(
    ("argv", "headline"),
    [
        (["GET", "/emails?status=sent"], "Read an email with Resend"),
        (["GET", "/emails?from=a?b"], "Read an email with Resend"),
        (["GET", "/emails/"], "Read an email with Resend"),
        (["GET", "/v1/123"], "Read /v1/123 with Resend"),
        (["POST", "/api_keys"], "Create an api key with Resend"),
        (["POST", "/api-keys"], "Create an api key with Resend"),
        (["POST", "/policies"], "Create a policy with Resend"),
        (["POST", "/addresses"], "Create an address with Resend"),
        (["GET", "/access"], "Read an access with Resend"),
        (["POST", "/Xrays"], "Create a Xray with Resend"),
    ],
)
def test_a_rest_path_reads_as_its_singular_resource_without_query_or_version(
    argv: list[str], headline: str
) -> None:
    assert _describe(argv).headline == headline


@pytest.mark.parametrize(
    ("argv", "headline", "facts"),
    [
        (
            ["POST", "/emails/49a3999c/cancel"],
            "Cancel an email with Resend",
            [("Email", "49a3999c", False)],
        ),
        (
            ["POST", "/domains/d1/records/r1/verify"],
            "Verify a record with Resend",
            [("Record", "r1", False)],
        ),
        (
            ["DELETE", "/emails/{email_id}"],
            "Delete an email with Resend",
            [("Email", "{email_id}", False)],
        ),
        (["POST", "/emails/batch"], "Create a batch with Resend", []),
    ],
)
def test_a_post_to_an_action_after_an_id_reads_the_action_as_the_verb(
    argv: list[str], headline: str, facts: Card
) -> None:
    description = _describe(argv)

    assert (description.headline, _facts(description)) == (headline, facts)


def test_a_query_option_shows_its_value_split_at_the_first_equals_sign_only() -> None:
    description = _describe(["GET", "/emails", "--query", "search=name=Launch", "--query", "sent"])

    assert _facts(description) == [("Search", "name=Launch", False)]


def test_a_body_shows_strings_numbers_and_lists_of_them_but_not_flags_or_objects() -> None:
    body = {
        "to": ["a@acme.dev", "b@acme.dev"],
        "draft": True,
        "meta": {"source": "x"},
        "tags": [{"name": "x"}],
        "reply_to": None,
        "count": 3,
    }

    description = _describe(["POST", "/audiences", "--json", json.dumps(body)])

    assert _facts(description) == [("To", "a@acme.dev, b@acme.dev", False), ("Count", "3", False)]


@pytest.mark.parametrize(
    ("argv", "headline"),
    [
        (["-v"], "Run a command with GitHub CLI"),
        (["status"], "Run status with GitHub CLI"),
        (["repo", "deploy-key", "add"], "Add a repo deploy key with GitHub CLI"),
    ],
)
def test_a_cli_reads_its_last_subcommand_as_the_verb_on_the_words_before_it(
    argv: list[str], headline: str
) -> None:
    assert _describe(argv, "GitHub CLI", "cli").headline == headline


def test_a_cli_flag_takes_its_value_after_an_equals_sign_or_as_the_next_word() -> None:
    description = _describe(
        [
            "issue",
            "create",
            "--label=area=api",
            "--draft",
            "-w",
            "--title",
            "Fix",
            "--dry-run",
            "yes",
        ],
        "GitHub CLI",
        "cli",
    )

    assert _facts(description) == [
        ("Label", "area=api", False),
        ("Title", "Fix", False),
        ("Dry run", "yes", False),
    ]


def test_a_value_up_to_the_limit_is_shown_and_a_longer_one_goes_behind_the_toggle() -> None:
    at_limit = "a" * 80
    longer = "b  " * 30

    shown = _describe(["issue", "create", "--title", at_limit], "GitHub CLI", "cli")
    hidden = _describe(["issue", "create", "--title", longer], "GitHub CLI", "cli")

    assert _facts(shown) == [("Title", at_limit, False)]
    assert _facts(hidden) == [("Title", " ".join(["b"] * 30), True)]


@pytest.mark.parametrize(
    ("timeout", "shown"),
    [
        (600, "up to 10 min"),
        (900, "up to 15 min"),
        (120, "up to 2 min"),
        (100, "up to 100 seconds"),
    ],
)
def test_a_long_call_says_first_how_long_it_may_run(timeout: int, shown: str) -> None:
    args = ["GET", "/domains", "--query", "limit=5"]
    plan = plan_call(make_connector_spec("rest"), args, timeout_seconds=timeout)

    description = describe_connector_call(plan, "Resend")

    assert [d.label for d in description.details] == ["Time limit", "Limit", "Command"]

    assert (description.details[0].label, description.details[0].value) == ("Time limit", shown)
    assert not description.details[0].expandable


def test_a_call_within_the_default_time_shows_no_time_limit() -> None:
    assert "Time limit" not in _shown(_describe(["GET", "/domains"]))
    plan = plan_call(make_connector_spec("rest"), ["GET", "/domains"], timeout_seconds=90)
    assert "Time limit" not in _shown(describe_connector_call(plan, "Resend"))


def test_a_form_body_shows_its_fields_on_the_card() -> None:
    description = _describe(
        ["POST", "/Accounts/AC1/Messages.json", "--form", "To=+15551234567", "--form", "Body=Hi"]
    )

    shown = {d.label: d.value for d in description.details}
    assert (shown["To"], shown["Message"]) == ("+15551234567", "Hi")
