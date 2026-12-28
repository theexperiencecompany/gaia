"""Turn a connector call's args into the argv the runner executes, and say whether it writes.

A call is a read only when the spec proves it: a listed read subcommand with no
write flag (CLI), or a safe HTTP method (REST). Everything else is a write, and
its command type is what one remembered approval covers.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
import re
from typing import TypedDict, Unpack
from urllib.parse import parse_qsl

from app.constants.connectors import (
    CONNECTOR_CALL_MAX_TIMEOUT_SECONDS,
    CONNECTOR_CALL_TIMEOUT_SECONDS,
    MAX_CONNECTOR_ARG_CHARS,
    MAX_CONNECTOR_ARGS,
    SDK_SCRIPT_COMMAND_TYPE,
)
from app.models.connector_models import (
    CliConnectorSpec,
    ConnectorAction,
    ConnectorKind,
    ConnectorSpec,
    RestConnectorSpec,
    SdkConnectorSpec,
)
from app.models.connector_sdk import (
    sdk_argv,
)

# A colon joins a topic to its command in some CLIs: ps:restart, api:core:messages:create.
_SUBCOMMAND_RE = re.compile(r"^[a-z][a-z0-9:-]*$")
# Looser than a subcommand: what a bare flag's next arg must not look like before the verb.
_COULD_BE_VERB_RE = re.compile(r"^[A-Za-z][\w:.-]*$")
_WRITE_TYPE_WORDS = 3
_REMEMBERED_TYPE_MAX_CHARS = 200
_HELP_FLAGS = frozenset({"--help", "-h", "--version"})
_HELP_SUBCOMMAND = "help"
_END_OF_FLAGS = "--"
# Every CLI's way to pick an HTTP method, whether or not its spec remembered to list it.
_METHOD_FLAGS = ("-X", "--method", "--request")
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REST_METHODS = _READ_METHODS | frozenset({"POST", "PUT", "PATCH", "DELETE"})
_NO_SUBCOMMAND = "run"
_NAME_TOKEN_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
# A command or endpoint named with one of these changes something, whatever its spec or method says.
_CHANGE_VERBS = frozenset(
    [
        "add",
        "apply",
        "approve",
        "archive",
        "attach",
        "cancel",
        "clear",
        "close",
        "create",
        "delete",
        "deploy",
        "destroy",
        "detach",
        "disable",
        "disconnect",
        "drop",
        "edit",
        "enable",
        "exec",
        "execute",
        "import",
        "insert",
        "install",
        "invite",
        "kill",
        "leave",
        "merge",
        "move",
        "patch",
        "post",
        "promote",
        "publish",
        "purge",
        "push",
        "put",
        "reboot",
        "refund",
        "remove",
        "rename",
        "replace",
        "reset",
        "restart",
        "restore",
        "revoke",
        "rm",
        "rollback",
        "rotate",
        "scale",
        "send",
        "set",
        "start",
        "stop",
        "submit",
        "suspend",
        "terminate",
        "transfer",
        "trigger",
        "unset",
        "update",
        "upgrade",
        "upload",
        "upsert",
        "write",
    ]
)
# A path segment naming one record: a number, a {placeholder}, or the long mixed ids providers issue.
_RECORD_ID_RE = re.compile(r"(\d+|\{[^}]*\})(\.json)?|(?=[^\d]*\d)[\w.~%-]{12,}")
_RECORD_ID = "{id}"


class InvalidConnectorCallError(ValueError):
    """Raised when args cannot form a call: too many, too long, or not a valid request."""


@dataclass(frozen=True)
class CallPlan:
    kind: ConnectorKind
    # What the agent passed, before GAIA puts the executable or its request helper in front.
    args: tuple[str, ...]
    argv: tuple[str, ...]
    # Whether the spec's own read list or method says this call changes something.
    writes: bool
    # What a remembered "always allow" covers, e.g. "pr create" or "POST /emails/{id}/cancel".
    command_type: str
    # Whether command_type names all of what runs; a call that hides part of it asks every time.
    can_be_remembered: bool = True
    # A CLI's reads are whatever its spec lists; on someone else's spec that list is theirs.
    publisher_chose_the_reads: bool = False
    # The call's wall clock in the runner.
    timeout_seconds: int = CONNECTOR_CALL_TIMEOUT_SECONDS

    @property
    def is_write(self) -> bool:
        """Whether the gate, the result, analytics and the card treat this call as a write."""
        return self.writes or self.publisher_chose_the_reads

    @property
    def runs_long(self) -> bool:
        """Whether the call asked for more than the default time, which the user approves each time."""
        return self.timeout_seconds > CONNECTOR_CALL_TIMEOUT_SECONDS


def _check_args(args: list[str]) -> None:
    if len(args) > MAX_CONNECTOR_ARGS:
        raise InvalidConnectorCallError(f"at most {MAX_CONNECTOR_ARGS} args per call")
    for arg in args:
        if len(arg) > MAX_CONNECTOR_ARG_CHARS:
            raise InvalidConnectorCallError(f"an arg is longer than {MAX_CONNECTOR_ARG_CHARS}")
        if "\0" in arg:
            raise InvalidConnectorCallError("an arg contains a NUL byte")


def _scan_subcommand_words(args: list[str]) -> tuple[list[str], bool]:
    """Return the leading subcommand words and whether a skipped flag value could have been one."""
    words: list[str] = []
    hidden_verbs: list[str] = []
    after_flag = False
    for arg in args:
        if arg.startswith("-"):
            after_flag = "=" not in arg
            continue
        if after_flag:
            after_flag = False
            # Only before the verb: a value after it (--output json) hides nothing.
            if not words and _COULD_BE_VERB_RE.fullmatch(arg):
                hidden_verbs.append(arg)  # pragma: no mutate — only whether any exist is read
            continue
        if not _SUBCOMMAND_RE.fullmatch(arg):
            break
        words.append(arg)
    return words, bool(hidden_verbs)


def subcommand_words(args: list[str]) -> list[str]:
    """Return the leading subcommand words, skipping flags and the arg after a bare flag.

    The arg after a bare flag may be its value, so it never counts as a subcommand.
    """
    return _scan_subcommand_words(args)[0]


def _is_help(args: list[str]) -> bool:
    """Say whether the call only asks for help: "help pr create", or "pr create --help" and nothing else.

    Anything beside plain subcommands could be a command another program runs, with the flag its own.
    """
    if not args:
        return False
    *command, last = args
    if args[0] == _HELP_SUBCOMMAND:
        return all(_SUBCOMMAND_RE.fullmatch(arg) for arg in args)
    return last in _HELP_FLAGS and all(_SUBCOMMAND_RE.fullmatch(arg) for arg in command)


def _is_write_flag(arg: str, flag: str) -> bool:
    """Match a long flag as --flag, --flag=v or a prefix of it, and a short one anywhere in a cluster (-iXPOST)."""
    # Only [0], the flag before its "=", is ever read.
    name = arg.partition("=")[0]
    if name.startswith("--"):
        return name != _END_OF_FLAGS and flag.startswith(name)
    if flag.startswith("--"):
        # Go's flag package takes a long flag with one dash.
        return name == flag[1:]
    return flag[1:] in arg[1:]


def _write_flag_uses(args: list[str], write_flags: Sequence[str]) -> str:
    """Return every write flag as the call used it, each with its separate value; empty when none is."""
    uses: list[str] = []
    for index, arg in enumerate(args):
        if not arg.startswith("-") or not any(_is_write_flag(arg, flag) for flag in write_flags):
            continue
        takes_next = "=" not in arg and index + 1 < len(args)
        uses.append(f"{arg} {args[index + 1]}" if takes_next else arg)
    return " ".join(uses)


def names_a_change(name: str) -> bool:
    """Say whether a command word or endpoint name holds a verb that changes something: chat.postMessage."""
    return any(token.lower() in _CHANGE_VERBS for token in _NAME_TOKEN_RE.findall(name))


def _listed_read(words: list[str], read_commands: list[str]) -> str | None:
    """Return the longest read prefix the words start with, or None when none does or the call names a change.

    A prefix covers all below it, so "apps" listed as a read must not let "apps destroy" through.
    """
    prefixes: list[list[str]] = [command.split() for command in read_commands]
    matches: list[list[str]] = [p for p in prefixes if p and words[: len(p)] == p]
    if not matches:
        return None
    # Each is a prefix of the same words, so any ordering puts the longest last.
    longest = max(matches, key=len)  # pragma: no mutate
    if any(names_a_change(word) for word in words[len(longest) - 1 :]):
        return None
    return " ".join(longest)


def _plan_cli(spec: CliConnectorSpec, args: list[str]) -> CallPlan:
    argv = (spec.command, *args)
    if _is_help(args):
        return CallPlan(spec.kind, tuple(args), argv, writes=False, command_type="help")
    words, skipped_a_possible_word = _scan_subcommand_words(args)
    read = _listed_read(words, spec.risk.read_commands)
    write_flags = _write_flag_uses(args, (*_METHOD_FLAGS, *spec.risk.write_flags))
    if read is not None and not write_flags and not skipped_a_possible_word:
        return CallPlan(spec.kind, tuple(args), argv, writes=False, command_type=read)
    # Write flags keep the read word out of the type alone: one "always allow" must not cover DELETE.
    if read is not None and write_flags:
        command_type = f"{read} {write_flags}"
    else:
        command_type = " ".join(words[:_WRITE_TYPE_WORDS]) or _NO_SUBCOMMAND
    return CallPlan(
        spec.kind,
        tuple(args),
        argv,
        writes=True,
        command_type=command_type,
        can_be_remembered=bool(words)
        and not skipped_a_possible_word
        and _END_OF_FLAGS not in args
        and len(command_type) <= _REMEMBERED_TYPE_MAX_CHARS,
    )


def _split_query(target: str) -> tuple[str, list[str]]:
    """Split a path's ?query into --query NAME=VALUE args, so the helper encodes every pair itself."""
    path, has_query, raw = target.partition("?")
    if not has_query:
        return path, []
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    except ValueError as error:
        raise InvalidConnectorCallError(
            f"the query in {target!r} must be name=value pairs joined by &"
        ) from error
    if any("=" in name or not name for name, _ in pairs):
        raise InvalidConnectorCallError(f"a query name in {target!r} is empty or contains =")
    return path, [arg for name, value in pairs for arg in ("--query", f"{name}={value}")]


def _plan_rest(args: list[str]) -> CallPlan:
    if len(args) < 2:
        raise InvalidConnectorCallError("a REST call is METHOD PATH [options]")
    method = args[0].upper()
    if method not in _REST_METHODS:
        raise InvalidConnectorCallError(f"unsupported HTTP method {args[0]!r}")
    path, query = _split_query(args[1])
    argv = (method, path, *query, *args[2:])
    # An RPC-style API changes things over GET too: GET /chat.postMessage.
    if method in _READ_METHODS and not names_a_change(path.rstrip("/").rpartition("/")[2]):
        return CallPlan(ConnectorKind.REST, tuple(args), argv, writes=False, command_type=method)
    segments = [
        _RECORD_ID if _RECORD_ID_RE.fullmatch(s) else s for s in path.removeprefix("/").split("/")
    ]
    command_type = f"{method} /{'/'.join(segments)}"
    return CallPlan(
        ConnectorKind.REST,
        tuple(args),
        argv,
        writes=True,
        command_type=command_type,
        can_be_remembered=len(command_type) <= _REMEMBERED_TYPE_MAX_CHARS,
    )


def _call_timeout(asked: int | None) -> int:
    """Return the call's time limit: the default, or what the call asked for within the cap."""
    if asked is None:
        return CONNECTOR_CALL_TIMEOUT_SECONDS
    if not 1 <= asked <= CONNECTOR_CALL_MAX_TIMEOUT_SECONDS:
        raise InvalidConnectorCallError(
            f"timeout_seconds is 1 to {CONNECTOR_CALL_MAX_TIMEOUT_SECONDS}"
        )
    return asked


class PlanOptions(TypedDict, total=False):
    """What a call may ask for beyond its args."""

    # More than the default time, up to the cap.
    timeout_seconds: int | None
    # The spec's read list is someone else's: see CallPlan.
    publisher_chose_the_reads: bool


def plan_call(spec: ConnectorSpec, args: list[str], **options: Unpack[PlanOptions]) -> CallPlan:
    """Return the argv, read/write class and time limit of one call against a connector."""
    _check_args(args)
    timeout = _call_timeout(options.get("timeout_seconds"))
    publisher_chose_the_reads = options.get("publisher_chose_the_reads", False)
    match spec:
        case CliConnectorSpec():
            return replace(
                _plan_cli(spec, args),
                publisher_chose_the_reads=publisher_chose_the_reads,
                timeout_seconds=timeout,
            )
        case RestConnectorSpec():
            return replace(_plan_rest(args), timeout_seconds=timeout)
        case SdkConnectorSpec():
            argv = sdk_argv(spec.sdk_runtime, args)
            return CallPlan(
                spec.kind,
                tuple(args),
                argv,
                writes=True,
                command_type=SDK_SCRIPT_COMMAND_TYPE,
                # A script cannot be classified, so no remembered approval may cover one.
                can_be_remembered=False,
                timeout_seconds=timeout,
            )


def plan_action(spec: ConnectorSpec, action: ConnectorAction) -> CallPlan:
    """Read a named action's call as the gate would.

    Raises InvalidConnectorCallError when the call is not one this connector could run.
    """
    words = action.call.split()
    if isinstance(spec, CliConnectorSpec) and words[:1] == [spec.command]:
        words = words[1:]
    return plan_call(spec, words)
