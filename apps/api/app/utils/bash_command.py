"""What a shell command runs, read from its text: the program, the tool a launcher starts, the row titles and any HTTP request."""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from pydantic import BaseModel

BASH_TOOL_NAME = "bash"
BASH_COMMAND_INPUT = "command"

_COMMAND_OPERATORS = ("&&", "||", ";", "|", "&", "\n")
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_DURATION = re.compile(r"^\d+(\.\d+)?[smhd]?$")
_REDIRECT = re.compile(r"^\d*[<>]")

# Setup a command leads with; the program that does the work comes after them.
_SHELL_SETUP_PROGRAMS = frozenset({"cd", "pushd", "export", "set", "unset", "source", "umask"})
_CHANGE_DIRECTORY_PROGRAM = "cd"

# Wrappers that run the program after them; each lists the flags that take a value.
_WRAPPER_VALUE_FLAGS: dict[str, tuple[str, ...]] = {
    "sudo": ("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"),
    "env": ("-u", "-C"),
    "time": (),
    "nohup": (),
    "command": (),
    "exec": (),
    "nice": ("-n",),
    "timeout": ("-s", "-k"),
}
_WRAPPERS_TAKING_A_DURATION = frozenset({"timeout"})

# Launchers and the word sequences after them that start another tool.
_LAUNCHER_SEQUENCES: dict[str, tuple[tuple[str, ...], ...]] = {
    "npx": ((),),
    "bunx": ((),),
    "uvx": ((),),
    "pnpm": (("dlx",), ("exec",)),
    "npm": (("exec",),),
    "yarn": (("dlx",), ("exec",)),
    "bun": (("x",),),
    "uv": (("run",), ("tool", "run")),
}
_MODULE_RUNNERS = frozenset({"python", "python3"})
_MODULE_FLAG = "-m"

# A subcommand that is only a verb for the word after it (`npm run build`).
_COMPOUND_SUBCOMMANDS = frozenset({"run", "exec", "dlx", "compose", "x"})


@dataclass(frozen=True)
class _HttpFlagSpec:
    """The flags of one HTTP client, split by what they do with the word after them."""

    method: tuple[str, ...]
    body: tuple[str, ...]
    value: tuple[str, ...]

    def takes_value(self, name: str) -> bool:
        return name in self.method or name in self.body or name in self.value


_CURL_FLAGS = _HttpFlagSpec(
    method=("-X", "--request"),
    body=("-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json", "-F", "--form"),
    value=(
        "-H", "--header", "-o", "--output", "-u", "--user", "-A", "--user-agent", "-e", "--referer",
        "-b", "--cookie", "-c", "--cookie-jar", "-m", "--max-time", "--connect-timeout", "-w",
        "--write-out", "-x", "--proxy", "-T", "--upload-file", "-z", "--time-cond", "-r", "--range",
        "-E", "--cert", "--resolve", "--retry", "-K", "--config", "-D", "--dump-header", "--cacert",
    ),
)  # fmt: skip
_WGET_FLAGS = _HttpFlagSpec(
    method=("--method",),
    body=("--post-data", "--post-file", "--body-data", "--body-file"),
    value=(
        "-O", "--output-document", "-o", "--output-file", "-a", "--append-output", "-P",
        "--directory-prefix", "-t", "--tries", "-T", "--timeout", "-U", "--user-agent", "-e",
        "--execute", "-w", "--wait", "--header", "--referer", "--user", "--password",
        "--load-cookies", "--save-cookies", "-i", "--input-file",
    ),
)  # fmt: skip
# httpie and xh: the method is a positional word, and body data is `key=value` items after the URL.
_HTTPIE_FLAGS = _HttpFlagSpec(
    method=(),
    body=(),
    value=(
        "-a", "--auth", "-A", "--auth-type", "-o", "--output", "-p", "--print", "--timeout",
        "--proxy", "--verify", "--session", "--session-read-only", "--cert", "--cert-key",
        "--max-redirects", "--format-options", "--ciphers",
    ),
)  # fmt: skip
_HTTP_CLIENT_FLAGS: dict[str, _HttpFlagSpec] = {
    "curl": _CURL_FLAGS,
    "wget": _WGET_FLAGS,
    "http": _HTTPIE_FLAGS,
    "https": _HTTPIE_FLAGS,
    "xh": _HTTPIE_FLAGS,
}
_HTTPIE_CLIENTS = frozenset({"http", "https", "xh"})
_HTTP_METHOD_WORD = re.compile(r"^[A-Z]+$")
_HTTPIE_ITEM = re.compile(r"[=:]")
_SCHEMED_URL = re.compile(r"^https?://", re.IGNORECASE)
_SCHEMELESS_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?(/|$)", re.IGNORECASE)
_QUOTED_WORD = re.compile(r"^([\"'])(.*)\1$", re.DOTALL)
_DEFAULT_HTTP_METHOD = "GET"
_BODY_METHOD = "POST"

_GENERIC_RUNNING_TITLE = "Running a command"
_GENERIC_RAN_TITLE = "Ran a command"
_CHANGING_DIRECTORY_TITLE = "Changing directory"
_CHANGED_DIRECTORY_TITLE = "Changed directory"


class HttpRequestDescription(BaseModel):
    """An HTTP request a command makes: its method and the host and path it targets, query string dropped."""

    method: str
    # None when the URL does not parse to a host (a `$VAR` or a template).
    host: str | None
    # `host/path` for a parsed URL, else the URL as typed without its query; empty when the command names none.
    target: str


class BashCommandDescription(BaseModel):
    """What a shell command runs, as its tool-call row shows it."""

    # The program as typed (`npx` for `npx vitest`); None when the command runs none.
    program: str | None
    # The program whose logo fits: the tool a launcher starts (`vitest` for `npx vitest`), else `program`.
    icon_program: str | None
    running_title: str
    ran_title: str
    # Set when the program is an HTTP client (curl, wget, httpie, xh).
    http: HttpRequestDescription | None


def _split_commands(line: str) -> list[list[str]]:
    """Split a shell line into commands, each a list of raw words; quotes and escapes stay inside their word."""
    commands: list[list[str]] = []
    words: list[str] = []
    word = ""
    quote: str | None = None

    def end_word() -> None:
        nonlocal word
        if word:
            words.append(word)
        word = ""

    def end_command() -> None:
        nonlocal words
        end_word()
        if words:
            commands.append(words)
        words = []

    i = 0
    while i < len(line):
        char = line[i]
        if quote:
            word += char
            if char == "\\" and quote == '"' and i + 1 < len(line):
                i += 1
                word += line[i]
            elif char == quote:
                quote = None
        elif char == "\\" and i + 1 < len(line):
            i += 1
            word += char + line[i]
        elif char in "\"'`":
            quote = char
            word += char
        elif operator := next((op for op in _COMMAND_OPERATORS if line.startswith(op, i)), None):
            end_command()
            i += len(operator) - 1
        elif char.isspace():
            end_word()
        else:
            word += char
        i += 1
    end_command()
    return commands


def _base_name(word: str) -> str:
    return word.split("/")[-1]


def _unwrap(words: list[str]) -> list[str]:
    """Drop a command's env assignments and wrappers (sudo, time), keeping the words that run."""
    index = 0
    while index < len(words):
        word = words[index]
        if _ENV_ASSIGNMENT.match(word):
            index += 1
            continue
        wrapper = _base_name(word)
        value_flags = _WRAPPER_VALUE_FLAGS.get(wrapper)
        if value_flags is None:
            break
        index += 1
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in value_flags else 1
        if (
            wrapper in _WRAPPERS_TAKING_A_DURATION
            and index < len(words)
            and _DURATION.match(words[index])
        ):
            index += 1
    return words[index:]


def _positionals(args: list[str]) -> list[str]:
    return [arg for arg in args if not arg.startswith("-") and not _REDIRECT.match(arg)]


def _launched_tool(program: str, args: list[str]) -> str | None:
    """Return the tool a launcher starts (vitest for npx vitest, pytest for uv run pytest), or None."""
    if program in _MODULE_RUNNERS:
        if _MODULE_FLAG not in args:
            return None
        module_at = args.index(_MODULE_FLAG) + 1
        return args[module_at] if module_at < len(args) and args[module_at] else None
    words = _positionals(args)
    for sequence in _LAUNCHER_SEQUENCES.get(program, ()):
        if all(at < len(words) and words[at] == word for at, word in enumerate(sequence)):
            tool = words[len(sequence)] if len(words) > len(sequence) else None
            return _base_name(tool) if tool else None
    return None


def _title_subject(program: str, args: list[str]) -> str:
    positional = _positionals(args)
    if not positional:
        return program
    first = positional[0]
    second = positional[1] if len(positional) > 1 else None
    if first in _COMPOUND_SUBCOMMANDS and second:
        return f"{program} {first} {second}"
    return f"{program} {first}"


def _unquote(word: str) -> str:
    quoted = _QUOTED_WORD.match(word)
    return quoted.group(2) if quoted else word


def _parse_url(value: str) -> tuple[str, str, str] | None:
    """Return the host with its port, the hostname and the path of a URL; None for an unresolved template, which the row shows unparsed."""
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if not hostname:
        return None
    host = f"{hostname}:{port}" if port is not None else hostname
    return host, hostname, "" if parts.path in ("", "/") else parts.path


def _url_target(word: str) -> tuple[str | None, str]:
    """Return the hostname and host/path of a URL word, query string dropped; no hostname when it is not a URL."""
    if _SCHEMED_URL.match(word):
        with_scheme: str | None = word
    elif _SCHEMELESS_HOST.match(word):
        with_scheme = f"https://{word}"
    else:
        with_scheme = None
    parsed = _parse_url(with_scheme) if with_scheme else None
    if parsed is None:
        return None, word.split("?")[0]
    host, hostname, path = parsed
    return hostname, f"{host}{path}"


def _split_flag(arg: str) -> tuple[str, str | None]:
    """Split a flag token into its name and the value written onto it (--data=x, -dx), if any."""
    if arg.startswith("--"):
        equals = arg.find("=")
        return (arg[:equals], arg[equals + 1 :]) if equals > 0 else (arg, None)
    return arg[:2], arg[2:] if len(arg) > 2 else None


@dataclass(frozen=True)
class _HttpArgs:
    flag_method: str | None
    body_flag: bool
    words: list[str]


def _scan_http_args(spec: _HttpFlagSpec, args: list[str]) -> _HttpArgs:
    """Scan one HTTP client invocation for its method flag, whether a body flag was given, and its plain words."""
    flag_method: str | None = None
    body_flag = False
    words: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if _REDIRECT.match(arg):
            continue
        if not arg.startswith("-"):
            words.append(_unquote(arg))
            continue
        name, value = _split_flag(arg)
        if not spec.takes_value(name):
            continue
        if value is None:
            if i >= len(args):
                break
            value = args[i]
            i += 1
        if name in spec.method:
            flag_method = _unquote(value).upper()
        if name in spec.body:
            body_flag = True
    return _HttpArgs(flag_method, body_flag, words)


def _describe_http_request(
    program: str, spec: _HttpFlagSpec, args: list[str]
) -> HttpRequestDescription:
    """Describe an HTTP client's request: its method (flag, httpie positional, or the body's default) and its URL's host and path."""
    scanned = _scan_http_args(spec, args)
    words = list(scanned.words)
    httpie = program in _HTTPIE_CLIENTS
    positional_method: str | None = None
    if httpie and len(words) > 1 and _HTTP_METHOD_WORD.match(words[0]):
        positional_method = words.pop(0)
    if httpie:
        url = words[0] if words else None
        body_given = any(_HTTPIE_ITEM.search(word) for word in words[1:])
    else:
        url = next(
            (word for word in words if _SCHEMED_URL.match(word) or _SCHEMELESS_HOST.match(word)),
            words[0] if words else None,
        )
        body_given = scanned.body_flag
    method = (
        scanned.flag_method
        or positional_method
        or (_BODY_METHOD if body_given else _DEFAULT_HTTP_METHOD)
    )
    host, target = _url_target(url) if url is not None else (None, "")
    return HttpRequestDescription(method=method, host=host, target=target)


def describe_bash_command(command: str) -> BashCommandDescription:
    """Describe what a shell command runs: its program, the logo's program, the row's titles and any HTTP request."""
    commands = [words for words in (_unwrap(c) for c in _split_commands(command)) if words]
    doing_work = next(
        (words for words in commands if _base_name(words[0]) not in _SHELL_SETUP_PROGRAMS), None
    )
    chosen = doing_work or (commands[0] if commands else [])
    if not chosen:
        return BashCommandDescription(
            program=None,
            icon_program=None,
            running_title=_GENERIC_RUNNING_TITLE,
            ran_title=_GENERIC_RAN_TITLE,
            http=None,
        )
    program = _base_name(chosen[0])
    args = chosen[1:]
    if program == _CHANGE_DIRECTORY_PROGRAM:
        return BashCommandDescription(
            program=program,
            icon_program=program,
            running_title=_CHANGING_DIRECTORY_TITLE,
            ran_title=_CHANGED_DIRECTORY_TITLE,
            http=None,
        )
    http_spec = _HTTP_CLIENT_FLAGS.get(program)
    http = _describe_http_request(program, http_spec, args) if http_spec else None
    # A client run without a URL (`curl --version`) is titled as the program, not as a request.
    if http is not None and http.target:
        return BashCommandDescription(
            program=program,
            icon_program=program,
            running_title=http.target,
            ran_title=http.target,
            http=http,
        )
    subject = _title_subject(program, args)
    return BashCommandDescription(
        program=program,
        icon_program=_launched_tool(program, args) or program,
        running_title=f"Running {subject}",
        ran_title=f"Ran {subject}",
        http=None,
    )


# The sections the bash tool's text output is made of; none is an error line.
_BASH_OUTPUT_HEADER = re.compile(r"^(exit_code:.*|stdout:|stderr:)$")
_STDERR_HEADER = re.compile(r"^stderr:$", re.MULTILINE)


def summarize_bash_failure(output: str) -> str:
    """Return the first error line of a failed bash run's output: its stderr's, else the first line that is no section header."""
    sections = _STDERR_HEADER.split(output, maxsplit=1)
    stderr = sections[1] if len(sections) > 1 else output
    lines = (line.strip() for line in stderr.split("\n"))
    return next((line for line in lines if line and not _BASH_OUTPUT_HEADER.match(line)), "")
