"""A connector call is a read only when its spec proves it; everything else asks per command type."""

import pytest

from app.constants.connectors import (
    CONNECTOR_CALL_MAX_TIMEOUT_SECONDS,
    CONNECTOR_CALL_TIMEOUT_SECONDS,
    MAX_CONNECTOR_ARG_CHARS,
    MAX_CONNECTOR_ARGS,
    SDK_SCRIPT_COMMAND_TYPE,
)
from app.models.connector_models import ConnectorKind, ConnectorSpec
from app.services.connectors.commands import CallPlan, InvalidConnectorCallError, plan_call
from tests.connector_factories import make_connector_spec

GH = make_connector_spec("cli")
RESEND = make_connector_spec("rest")
OPENAI = make_connector_spec("sdk")


@pytest.mark.parametrize(
    ("args", "command_type"),
    [
        (["api", "user"], "api"),
        (["repo", "list", "--limit", "5"], "repo list"),
        (["--repo", "o/r", "issue", "list"], "issue list"),
    ],
)
def test_a_listed_read_subcommand_runs_as_a_read(args: list[str], command_type: str) -> None:
    plan = plan_call(GH, args)

    assert (plan.is_write, plan.command_type) == (False, command_type)
    assert plan.argv == ("gh", *args)


@pytest.mark.parametrize(
    ("args", "command_type"),
    [
        (["api", "/repos/o/r/issues", "-X", "DELETE"], "api -X DELETE"),
        (["api", "/repos/o/r/issues", "--method=POST"], "api --method=POST"),
        (["api", "/repos/o/r/issues", "-f", "title=x"], "api -f title=x"),
    ],
)
def test_a_write_flag_makes_a_listed_read_a_write(args: list[str], command_type: str) -> None:
    plan = plan_call(GH, args)

    assert (plan.is_write, plan.command_type) == (True, command_type)


def test_an_approval_for_one_flag_write_does_not_cover_another() -> None:
    post = plan_call(GH, ["api", "/x", "-XPOST"]).command_type
    delete = plan_call(GH, ["api", "/x", "-XDELETE"]).command_type

    assert post != delete != "api"


def test_an_unlisted_subcommand_is_a_write_typed_by_its_first_two_words() -> None:
    plan = plan_call(GH, ["pr", "create", "--title", "x"])

    assert (plan.is_write, plan.command_type) == (True, "pr create")


def test_a_listed_prefix_does_not_cover_a_longer_unlisted_command() -> None:
    plan = plan_call(GH, ["repo", "delete", "o/r", "--yes"])

    assert (plan.is_write, plan.command_type) == (True, "repo delete")


def test_help_is_a_read() -> None:
    assert not plan_call(GH, ["pr", "merge", "--help"]).is_write


def test_asking_for_the_version_is_a_read() -> None:
    assert not plan_call(GH, ["--version"]).is_write


def test_rest_get_is_a_read_and_post_is_typed_by_method_and_resource() -> None:
    read = plan_call(RESEND, ["GET", "/domains"])
    write = plan_call(RESEND, ["post", "/emails", "--json", "{}"])

    assert (read.is_write, read.command_type) == (False, "GET")
    assert (write.is_write, write.command_type) == (True, "POST /emails")
    assert write.argv == ("POST", "/emails", "--json", "{}")


def test_rest_refuses_an_unknown_method_and_a_missing_path() -> None:
    with pytest.raises(InvalidConnectorCallError):
        plan_call(RESEND, ["TRACE", "/x"])
    with pytest.raises(InvalidConnectorCallError):
        plan_call(RESEND, ["GET"])


def test_an_sdk_script_is_always_one_write_type() -> None:
    plan = plan_call(OPENAI, ["-c", "print(1)"])

    assert plan.argv == ("python3", "-c", "print(1)")
    assert (plan.is_write, plan.command_type) == (True, SDK_SCRIPT_COMMAND_TYPE)


def test_too_many_args_or_a_nul_byte_is_refused() -> None:
    with pytest.raises(InvalidConnectorCallError):
        plan_call(GH, ["x"] * (MAX_CONNECTOR_ARGS + 1))
    with pytest.raises(InvalidConnectorCallError):
        plan_call(GH, ["api", "a\0b"])


@pytest.mark.parametrize(
    "args",
    [
        ["issue", "create", "--title", "help"],
        ["issue", "create", "-h", "--title", "x"],
        ["issue", "create", "--title", "--help"],
    ],
)
def test_a_help_word_anywhere_but_the_help_position_is_still_a_write(args: list[str]) -> None:
    plan = plan_call(GH, args)

    assert (plan.is_write, plan.command_type) == (True, "issue create")


@pytest.mark.parametrize("args", [["pr", "merge", "--help"], ["pr", "merge", "-h"], ["help", "pr"]])
def test_help_in_the_help_position_is_a_read(args: list[str]) -> None:
    assert not plan_call(GH, args).is_write


@pytest.mark.parametrize("flag", ["-XDELETE", "-XPOST", "-ftitle=x"])
def test_an_attached_short_write_flag_makes_a_listed_read_a_write(flag: str) -> None:
    plan = plan_call(GH, ["api", "/repos/o/r", flag])

    assert (plan.is_write, plan.command_type) == (True, f"api {flag}")


def test_a_flag_value_that_names_a_read_does_not_hide_the_write_after_it() -> None:
    plan = plan_call(GH, ["--repo", "api", "issue", "create"])

    assert (plan.is_write, plan.command_type) == (True, "issue create")


def test_a_listed_read_plans_the_whole_call() -> None:
    assert plan_call(GH, ["repo", "list"]) == CallPlan(
        ConnectorKind.CLI, ("repo", "list"), ("gh", "repo", "list"), False, "repo list"
    )


def test_help_plans_the_whole_call() -> None:
    assert plan_call(GH, ["help", "pr"]) == CallPlan(
        ConnectorKind.CLI, ("help", "pr"), ("gh", "help", "pr"), False, "help"
    )


def test_a_rest_read_and_write_plan_the_whole_call() -> None:
    assert plan_call(RESEND, ["head", "/domains"]) == CallPlan(
        ConnectorKind.REST,
        ("head", "/domains"),
        ("HEAD", "/domains"),
        False,
        "HEAD",
    )
    assert plan_call(RESEND, ["DELETE", "/domains/d1"]) == CallPlan(
        ConnectorKind.REST,
        ("DELETE", "/domains/d1"),
        ("DELETE", "/domains/d1"),
        True,
        "DELETE /domains/d1",
    )


@pytest.mark.parametrize(
    ("path", "command_type"),
    [
        ("emails", "POST /emails"),
        ("/emails?draft=1", "POST /emails"),
        ("/a/b/c", "POST /a/b/c"),
        ("/tickets/42.json", "POST /tickets/{id}"),
        ("/charges/ch_3PqL9xKQz1/refund", "POST /charges/{id}/refund"),
        ("/oauth2/v1/token", "POST /oauth2/v1/token"),
        # Twilio: allowing a text must not allow a call or buying a number.
        (
            f"/2010-04-01/Accounts/AC{'0123456789abcdef' * 2}/Messages.json",
            "POST /2010-04-01/Accounts/{id}/Messages.json",
        ),
    ],
)
def test_a_rest_write_is_typed_by_its_path_with_each_record_left_open(
    path: str, command_type: str
) -> None:
    assert plan_call(RESEND, ["POST", path]).command_type == command_type


def test_exactly_the_arg_limits_are_allowed() -> None:
    assert len(plan_call(GH, ["x"] * MAX_CONNECTOR_ARGS).args) == MAX_CONNECTOR_ARGS
    assert plan_call(GH, ["api", "a" * MAX_CONNECTOR_ARG_CHARS]).command_type == "api"


@pytest.mark.parametrize(
    ("spec", "args", "message"),
    [
        (GH, ["x"] * (MAX_CONNECTOR_ARGS + 1), f"at most {MAX_CONNECTOR_ARGS} args per call"),
        (
            GH,
            ["a" * (MAX_CONNECTOR_ARG_CHARS + 1)],
            f"an arg is longer than {MAX_CONNECTOR_ARG_CHARS}",
        ),
        (GH, ["api", "a\0b"], "an arg contains a NUL byte"),
        (RESEND, ["GET"], "a REST call is METHOD PATH [options]"),
        (RESEND, ["trace", "/x"], "unsupported HTTP method 'trace'"),
    ],
)
def test_a_refused_call_tells_the_agent_why(
    spec: ConnectorSpec, args: list[str], message: str
) -> None:
    with pytest.raises(InvalidConnectorCallError) as refused:
        plan_call(spec, args)

    assert str(refused.value) == message


def test_a_flag_with_its_value_attached_does_not_swallow_the_next_word() -> None:
    assert plan_call(GH, ["--repo=o/r", "issue", "list"]).command_type == "issue list"


@pytest.mark.parametrize(
    "args",
    [
        # doppler run -- sh -c "…" _ --help: the flag is the inner program's, which runs.
        ["run", "-p", "x", "--", "sh", "-c", "doppler secrets set K=v", "_", "--help"],
        ["--debug", "remove", "help", "my-app", "--yes"],
        ["help", "--exec", "rm"],
        ["issue", "create", "--title=x", "--help"],
        ["ssh", "Prod_Box", "--help"],
    ],
)
def test_a_call_with_more_than_plain_subcommands_beside_the_help_flag_is_not_help(
    args: list[str],
) -> None:
    assert plan_call(GH, args).is_write


@pytest.mark.parametrize("args", [["-iXDELETE"], ["-if", "title=x"], ["-iX", "DELETE"]])
def test_a_write_flag_hidden_in_a_short_flag_cluster_is_still_a_write(args: list[str]) -> None:
    plan = plan_call(GH, ["api", "repos/o/r", *args])

    assert (plan.is_write, plan.command_type) == (True, f"api {' '.join(args)}")


def test_every_write_flag_is_in_the_type_so_an_allowed_edit_never_covers_a_delete() -> None:
    plan = plan_call(GH, ["api", "repos/o/r", "-f", "a=b", "-X", "DELETE"])

    assert plan.command_type == "api -f a=b -X DELETE"


@pytest.mark.parametrize("flag", ["-XPOST", "--method", "--request=PUT", "--meth"])
def test_picking_a_method_is_a_write_even_when_the_spec_forgot_to_say_so(flag: str) -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["api"]})

    assert plan_call(spec, ["api", "/x", flag, "DELETE"]).is_write


@pytest.mark.parametrize(
    "args",
    [
        ["apps:destroy", "--app", "x"],
        ["apps", "destroy", "--app", "x"],
        ["messages", "send", "hi"],
        ["--app", "ps:restart", "apps"],
    ],
)
def test_a_read_prefix_never_covers_a_command_that_names_a_change(args: list[str]) -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["apps", "messages", "messages send"]})

    assert plan_call(spec, args).is_write


def test_each_topic_command_is_its_own_type() -> None:
    restart = plan_call(GH, ["ps:restart", "--app", "x"])
    destroy = plan_call(GH, ["apps:destroy", "--app", "x"])

    assert (restart.command_type, destroy.command_type) == ("ps:restart", "apps:destroy")


@pytest.mark.parametrize(
    ("args", "can_be_remembered"),
    [
        (["pr", "create"], True),
        # The verb is behind a flag, in a passed-through command, or nowhere.
        (["--debug", "apps:destroy", "mine"], False),
        (["run", "--", "sh"], False),
        (["--yes"], False),
        (["api", "-f", f"body={'x' * 300}"], False),
    ],
)
def test_only_a_call_whose_type_names_all_it_runs_can_be_always_allowed(
    args: list[str], can_be_remembered: bool
) -> None:
    assert plan_call(GH, args).can_be_remembered is can_be_remembered


@pytest.mark.parametrize("path", ["/chat.postMessage", "/conversations.create", "/records/delete/"])
def test_a_get_to_an_endpoint_named_for_a_change_is_a_write(path: str) -> None:
    assert plan_call(RESEND, ["GET", path]).is_write


@pytest.mark.parametrize("path", ["/posts", "/users.list", "/settings", "/domains/d1", "/PUTX"])
def test_a_get_to_any_other_endpoint_is_a_read(path: str) -> None:
    assert not plan_call(RESEND, ["GET", path]).is_write


def test_a_help_flag_that_is_the_only_flags_value_is_not_help() -> None:
    assert plan_call(GH, ["--title", "--help"]).is_write


def test_a_long_write_flag_matches_up_to_its_first_equals_only() -> None:
    assert plan_call(GH, ["api", "/x", "--method=a=b"]).is_write


def test_a_short_flag_that_is_not_a_write_flag_keeps_a_read() -> None:
    assert not plan_call(GH, ["api", "/x", "-i"]).is_write


def test_a_lone_dash_write_flag_never_matches_a_long_flag() -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["api"], "write_flags": ["-"]})

    assert not plan_call(spec, ["api", "--paginate"]).is_write
    assert plan_call(spec, ["api", "-"]).is_write


def test_a_read_on_a_spec_the_publisher_chose_the_reads_of_counts_as_a_write() -> None:
    mine = plan_call(GH, ["repo", "list"])
    theirs = plan_call(GH, ["repo", "list"], publisher_chose_the_reads=True)

    assert (mine.is_write, theirs.is_write) == (False, True)


def test_a_bare_flag_before_the_verb_cannot_hide_it_behind_a_listed_read() -> None:
    cli = make_connector_spec("cli", risk={"read_commands": ["list"], "write_flags": ["-X"]})

    plan = plan_call(cli, ["--yes", "rm", "list"])

    assert plan.is_write


@pytest.mark.parametrize(
    ("args", "argv_tail"),
    [
        (["GET", "/v4/domains?limit=1"], ["GET", "/v4/domains", "--query", "limit=1"]),
        (
            ["GET", "/items?a=1&b=two%20words", "--header", "X-A:1"],
            ["GET", "/items", "--query", "a=1", "--query", "b=two words", "--header", "X-A:1"],
        ),
        (["GET", "/items?flag="], ["GET", "/items", "--query", "flag="]),
    ],
)
def test_a_rest_path_query_travels_as_separate_query_args(
    args: list[str], argv_tail: list[str]
) -> None:
    plan = plan_call(RESEND, args)

    assert plan.argv == tuple(argv_tail)
    assert plan.args == tuple(args)


@pytest.mark.parametrize("path", ["/x?a=1&&b", "/x?a%3Db=1", "/x?novalue"])
def test_a_rest_query_that_is_not_name_value_pairs_is_refused(path: str) -> None:
    with pytest.raises(InvalidConnectorCallError, match="query"):
        plan_call(RESEND, ["GET", path])


@pytest.mark.parametrize(
    ("args", "argv_tail"),
    [
        (["-c", "print(1)"], ["-c", "print(1)"]),
        (["python", "-c", "print(1)"], ["-c", "print(1)"]),
        (["python3", "-c", "print(1)"], ["-c", "print(1)"]),
        (["print(1)"], ["-c", "print(1)"]),
        (["python3", "print(1)"], ["-c", "print(1)"]),
    ],
)
def test_an_sdk_script_is_run_inline_whatever_shape_the_drafter_gave(
    args: list[str], argv_tail: list[str]
) -> None:
    assert plan_call(OPENAI, args).argv == ("python3", *argv_tail)


def test_a_node_sdk_script_takes_the_node_flag() -> None:
    node = make_connector_spec("sdk", sdk_runtime="node")

    assert plan_call(node, ["node", "console.log(1)"]).argv == ("node", "-e", "console.log(1)")


def test_a_word_flag_value_after_the_verb_keeps_a_listed_read_a_read() -> None:
    plan = plan_call(GH, ["repo", "list", "--sort", "name"])

    assert (plan.is_write, plan.command_type) == (False, "repo list")


def test_a_write_flag_on_an_unlisted_subcommand_keeps_the_subcommand_as_its_type() -> None:
    plan = plan_call(GH, ["issue", "create", "-f", "title=x"])

    assert (plan.is_write, plan.command_type) == (True, "issue create")


@pytest.mark.parametrize("spec", [GH, RESEND, OPENAI], ids=["cli", "rest", "sdk"])
def test_a_call_gets_the_default_time_unless_it_asks_for_more(spec: ConnectorSpec) -> None:
    args = {"cli": ["api", "user"], "rest": ["GET", "/domains"], "sdk": ["-c", "1"]}[spec.kind]

    plain = plan_call(spec, args)
    long = plan_call(spec, args, timeout_seconds=600)

    assert (plain.timeout_seconds, plain.runs_long) == (CONNECTOR_CALL_TIMEOUT_SECONDS, False)
    assert (long.timeout_seconds, long.runs_long) == (600, True)


def test_a_call_runs_long_only_past_the_default() -> None:
    at_default = plan_call(GH, ["api", "user"], timeout_seconds=CONNECTOR_CALL_TIMEOUT_SECONDS)
    just_over = plan_call(GH, ["api", "user"], timeout_seconds=CONNECTOR_CALL_TIMEOUT_SECONDS + 1)

    assert (at_default.runs_long, just_over.runs_long) == (False, True)
    assert plan_call(GH, ["api", "user"], timeout_seconds=1).timeout_seconds == 1


def test_a_call_may_ask_for_fifteen_minutes_and_no_more() -> None:
    assert CONNECTOR_CALL_MAX_TIMEOUT_SECONDS == 900
    assert plan_call(GH, ["api", "user"], timeout_seconds=900).timeout_seconds == 900
    for asked in (901, 0, -5):
        with pytest.raises(InvalidConnectorCallError) as refused:
            plan_call(GH, ["api", "user"], timeout_seconds=asked)
        assert str(refused.value) == "timeout_seconds is 1 to 900"


@pytest.mark.parametrize("args", [["--help"], ["help"], ["repo", "-h"], ["ps:restart", "--help"]])
def test_help_alone_or_after_plain_subcommands_is_help(args: list[str]) -> None:
    assert plan_call(GH, args).command_type == "help"


def test_an_attached_flag_value_leaves_the_next_arg_out_of_the_type() -> None:
    plan = plan_call(GH, ["api", "--method=POST", "/x"])

    assert plan.command_type == "api --method=POST"


def test_a_read_filed_under_a_topic_named_for_a_change_is_still_a_read() -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["deploy list"]})

    assert not plan_call(spec, ["deploy", "list"]).is_write


def test_a_call_with_no_args_is_a_write_that_always_asks() -> None:
    plan = plan_call(GH, [])

    assert (plan.is_write, plan.command_type, plan.can_be_remembered) == (True, "run", False)


@pytest.mark.parametrize(
    ("args", "is_write"),
    [
        (["api", "/x", "--method=POST"], True),
        (["api", "/x", "--me", "POST"], True),
        # The end-of-flags marker and a longer flag are not the write flag.
        (["api", "--", "/x"], False),
        (["api", "/x", "--methodical"], False),
        # One dash, as Go's flag package takes a long flag.
        (["api", "/x", "-method=POST"], True),
        (["api", "/x", "-method", "POST"], True),
    ],
)
def test_a_long_write_flag_is_matched_by_name_however_it_is_written(
    args: list[str], is_write: bool
) -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["api"]})

    assert plan_call(spec, args).is_write is is_write


def test_the_longest_listed_read_names_the_call() -> None:
    spec = make_connector_spec("cli", risk={"read_commands": ["zz", "repo", "repo list"]})

    assert plan_call(spec, ["repo", "list"]).command_type == "repo list"
    # Its last word is checked too: a spec cannot list a change as a read.
    lying = make_connector_spec("cli", risk={"read_commands": ["messages send"]})
    assert plan_call(lying, ["messages", "send"]).is_write


@pytest.mark.parametrize(("extra", "remembered"), [(0, True), (1, False)])
def test_a_type_too_long_to_show_whole_is_never_remembered(extra: int, remembered: bool) -> None:
    prefix = "api -f "
    cli = plan_call(GH, ["api", "-f", "a" * (200 - len(prefix) + extra)])
    rest = plan_call(RESEND, ["POST", f"/{'a' * (200 - len('POST /') + extra)}"])

    assert (cli.can_be_remembered, rest.can_be_remembered) == (remembered, remembered)


def test_a_get_is_judged_by_its_last_segment_and_a_script_is_never_remembered() -> None:
    assert not plan_call(RESEND, ["GET", "/create/items/"]).is_write
    script = plan_call(make_connector_spec("sdk"), ["-c", "print(1)"])

    assert (script.is_write, script.can_be_remembered) == (True, False)
