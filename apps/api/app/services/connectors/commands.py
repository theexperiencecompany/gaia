"""Turn a connector call's args into the argv the runner executes, and say whether it writes.

A call is a read only when the spec proves it: a listed read subcommand with no
write flag (CLI), or a safe HTTP method (REST). Everything else is a write, and
its command type is what one remembered approval covers.
"""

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

_SUBCOMMAND_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_WRITE_TYPE_WORDS = 2
_HELP_FLAGS = frozenset({"--help", "-h", "--version"})
_HELP_SUBCOMMAND = "help"
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REST_METHODS = _READ_METHODS | frozenset({"POST", "PUT", "PATCH", "DELETE"})
_NO_SUBCOMMAND = "run"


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
    # What a remembered "always allow" covers, e.g. "pr create" or "POST /emails".
    command_type: str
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
            if not words and _SUBCOMMAND_RE.fullmatch(arg):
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


def _is_bare_flag(arg: str) -> bool:
    return arg.startswith("-") and "=" not in arg


def _is_help(args: list[str], words: list[str]) -> bool:
    """Say whether the call asks for help: the help subcommand, or a help flag last and not a value."""
    if words[:1] == [_HELP_SUBCOMMAND]:
        return True
    if not args or args[-1] not in _HELP_FLAGS:
        return False
    return len(args) < 2 or not _is_bare_flag(args[-2])


def _is_write_flag(arg: str, flag: str) -> bool:
    """Match a long flag as --flag or --flag=v, and a short one also with its value attached (-XPOST)."""
    if flag.startswith("--"):
        return arg.split("=", 1)[0] == flag  # pragma: no mutate — only [0] is read
    return arg.startswith(flag) and not arg.startswith("--")


def _write_flag_use(args: list[str], write_flags: list[str]) -> str | None:
    """Return the first write flag as the call used it, with its separate value, or None."""
    for index, arg in enumerate(args):
        if not arg.startswith("-") or not any(_is_write_flag(arg, flag) for flag in write_flags):
            continue
        return f"{arg} {args[index + 1]}" if arg in write_flags and index + 1 < len(args) else arg
    return None


def _listed_read(words: list[str], read_commands: list[str]) -> str | None:
    """Return the longest read prefix the words start with, or None when none does."""
    prefixes: list[list[str]] = [command.split() for command in read_commands]
    matches: list[list[str]] = [p for p in prefixes if p and words[: len(p)] == p]
    if not matches:
        return None
    longest = max(len(match) for match in matches)
    return " ".join(next(match for match in matches if len(match) == longest))


def _plan_cli(spec: CliConnectorSpec, args: list[str]) -> CallPlan:
    argv = (spec.command, *args)
    words, skipped_a_possible_word = _scan_subcommand_words(args)
    if _is_help(args, words):
        return CallPlan(spec.kind, tuple(args), argv, writes=False, command_type="help")
    read = _listed_read(words, spec.risk.read_commands)
    write_flag = _write_flag_use(args, spec.risk.write_flags)
    if read is not None and write_flag is None and not skipped_a_possible_word:
        return CallPlan(spec.kind, tuple(args), argv, writes=False, command_type=read)
    # A write flag keeps the read word out of the type alone: one "always allow" must not cover DELETE.
    if read is not None and write_flag is not None:
        command_type = f"{read} {write_flag}"
    else:
        command_type = " ".join(words[:_WRITE_TYPE_WORDS]) or _NO_SUBCOMMAND
    return CallPlan(spec.kind, tuple(args), argv, writes=True, command_type=command_type)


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
    if method in _READ_METHODS:
        return CallPlan(ConnectorKind.REST, tuple(args), argv, writes=False, command_type=method)
    # Only [0] of the split is read, so its maxsplit is unobservable.
    segment = path.lstrip("/").split("/", 1)[0]  # pragma: no mutate
    command_type = f"{method} /{segment}"
    return CallPlan(ConnectorKind.REST, tuple(args), argv, writes=True, command_type=command_type)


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
                timeout_seconds=timeout,
            )


def plan_action(spec: ConnectorSpec, action: ConnectorAction) -> CallPlan:
    """Read a named action's call as the gate would.

    Raises InvalidConnectorCallError when the call is not one this connector could run.
    """
    words = action.call.split()
    match spec:
        case SdkConnectorSpec():
            # An SDK action names a function; what runs is always a script.
            words = ["-c", action.call]
        case CliConnectorSpec() if words[:1] == [spec.command]:
            words = words[1:]
    return plan_call(spec, words)
