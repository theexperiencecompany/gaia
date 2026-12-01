"""How an SDK connector's script runs: the runtime's interpreter and the argv it takes."""

from collections.abc import Sequence
from enum import StrEnum


class SdkRuntime(StrEnum):
    PYTHON = "python"
    NODE = "node"


_SDK_INTERPRETERS = {SdkRuntime.PYTHON: "python3", SdkRuntime.NODE: "node"}
_SDK_SCRIPT_FLAGS = {SdkRuntime.PYTHON: "-c", SdkRuntime.NODE: "-e"}
_SDK_INTERPRETER_NAMES = frozenset({"python", "python3", "node", "nodejs"})


def sdk_interpreter(runtime: SdkRuntime) -> str:
    """Return the executable an SDK connector's script runs under."""
    return _SDK_INTERPRETERS[runtime]


def sdk_argv(runtime: SdkRuntime, args: Sequence[str]) -> tuple[str, ...]:
    """Return the interpreter's argv for an SDK call, however the drafter wrote the script's args.

    A leading interpreter name is dropped and a bare script gets the runtime's inline flag.
    """
    rest = list(args)
    if rest and rest[0] in _SDK_INTERPRETER_NAMES:
        rest = rest[1:]
    if rest and not rest[0].startswith("-"):
        rest = [_SDK_SCRIPT_FLAGS[runtime], *rest]
    return (sdk_interpreter(runtime), *rest)


def sdk_command_shape(runtime: SdkRuntime) -> str:
    """Return how an SDK call looks on the connect card, its script elided."""
    return f"{sdk_interpreter(runtime)} {_SDK_SCRIPT_FLAGS[runtime]} <script>"
