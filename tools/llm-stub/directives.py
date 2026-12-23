"""Directive protocol for the scripted LLM stub.

Pure stdlib — no third-party imports — so the parser and turn-counter can be
unit-tested without booting the HTTP server or resolving the stub's runtime deps.

A test authors its script inline, in the message it sends GAIA. The stub reads
the LATEST user message in each chat-completions request (or a Responses API
request's input) and parses ordered directives out of it:

    [[tool:<name> <json-args>]]   one scripted tool call (repeatable, ordered)
    [[say:<text>]]                the final assistant reply (at most one, terminal)
    [[fail:<message>]]            fault injection: the final call breaks after
                                  streaming the say text (if any) — a mid-stream
                                  provider failure, deterministic for sim tests
    [[wait:<ms>]]                 hold the next step this long before answering
    [[pace:<ms>]]                 stream the say text one word per chunk, this
                                  far apart
    [[narrate:<text>]]            text the front door streams with its hand-off
                                  call, a preamble that stays above the reply
    [[react:<emoji>]]             the front door answers the newest message with
                                  this reaction instead of words

Timing: a wait belongs to the next tool directive after it, or to the final
reply when no tool follows; consecutive waits add up. Each tier waits only on
the steps it emits itself: the front door forwards executor tools at once (the
executor waits on them), and the say is emitted, and waited on, by the tier that
reaches it. After a hand-off the front door stays silent; the say reaches the
user once, when it re-voices the finished work. A script whose closing has a
fail scripts the front door's own turn, so it says the reply there.

The stub is stateless. On every invocation it re-derives where in the script it
is by counting the tool-call turns already present in the request's message list
after that user message, then emits the next pending tool call — or the say-text
once every tool directive has been consumed. A message with no directives yields
a fixed canned reply.

Two-agent awareness: GAIA's front-door ``comms_agent`` only has the
``call_executor`` hand-off tool; the real work runs in ``executor_agent`` with
the full tool registry. So a directive naming a tool that is NOT bound in the
current request, while ``call_executor`` IS bound, is a signal that this
invocation is the front door: the stub emits a single ``call_executor`` call
that forwards the whole script as the task. ``call_executor`` re-injects that
text as the executor's task message, where the same directives are parsed again
and executed directly. One ``call_executor`` turn therefore stands in for every
consecutive executor-tool directive.

A tool directive's args are terminated by the JSON value itself, not by the
first ``]]``, so args may contain a literal ``]]`` — including a whole nested
directive, at any depth. That is what a hand-off script needs: the outer
directive carries the next tier's script inside its ``task`` argument.

Limitations (documented, not silently handled):
- A ``[[say:…]]`` body is plain text and ends at the first ``]]``, so say text
  cannot itself contain that sequence. Put nested scripts in tool args.
- A directive opened but never closed raises ``DirectiveError`` rather than
  being ignored — a truncated script must not degrade into the canned reply.
- A single script should target one agent level. Mixing comms-only tools
  (``add_memory``/``search_memory``) with executor tools in one script is not
  supported, because forwarding replays the full script to the executor.
- A quoted copy of a script (the previous run's task, escaped inside a JSON
  string) is recognised by its escaped args and skipped to the end of that
  string. A quoted directive with NO args that is not preceded by one with
  args looks exactly like a live one and is executed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
import json
import re
from typing import Any, cast

DEFAULT_REPLY = "ok (llm-stub)"
# The front door's turn right after a hand-off: the result arrives on its own, so
# comms stays silent (STAY_SILENT_TOOL_NAME, apps/api/app/constants/comms.py) rather
# than saying the script's reply, which the result then says a second time.
STAY_SILENT_TOOL = "stay_silent"
# Comms names the user's messages each reply answers by their [#n] handle.
ANSWERED_TOOL = "answered"
# Comms answers a message with a reaction instead of words (REACT_TOOL_NAME).
REACT_TOOL = "react"
_MESSAGE_HANDLE = r"^\[#(\d+)\] "
_HANDLE_RE = re.compile(_MESSAGE_HANDLE + r'|^#(\d+) "', re.MULTILINE)
# A hand-off's task is the request as the user wrote it, which is what the brief quotes.
_LEADING_HANDLE_RE = re.compile(_MESSAGE_HANDLE)
HAND_OFF_SILENCE_ARGS = {"reason": "the result arrives on its own"}
CALL_EXECUTOR_TOOL = "call_executor"
# call_executor's required args beyond the task, so a scripted hand-off is a call
# the real tool accepts. Exported rather than inlined so the stub's tests pin the
# real value instead of a copy that can drift; the API suite validates the whole
# hand-off against call_executor's own schema.
SCRIPTED_CRITERIA = ["scripted directives executed"]
SCRIPTED_HAND_OFF_ARGS: dict[str, Any] = {
    "acceptance_criteria": SCRIPTED_CRITERIA,
    "desired_outcome": "the scripted directives run",
    "time_horizon": "one_shot",
}
# The bigtool executor binds tools at inference: when a scripted tool is not yet
# bound, the stub first emits retrieve_tools(exact_tool_names=[name]) so the
# graph binds it, then emits the tool itself on the next invocation.
RETRIEVE_TOOLS_TOOL = "retrieve_tools"
# The execute proxy: integration tools are never bound (retrieve_tools returns
# their schema docs instead), so a tool still unbound after one retrieval routes
# through execute — retrieving it again would loop forever.
EXECUTE_TOOL = "execute"
# An approval's wake (app/services/hil/ticket.py): the work redeems a plain yes with
# execute(tool_name="approve", data={"id": ...}), and redoes a yes with a change as
# execute(<the tool>, <the changed args>, amends=<id>). A real model follows the
# ticket; the stub does the same, or no approved call would ever run under sim.
_APPROVAL_TICKET_RE = re.compile(r"APPROVAL_READY (?P<id>[^\s:]+):")
_PLAIN_REDEEM_MARK = 'execute(tool_name="approve"'
APPROVE_TOOL = "approve"
# A gated call's result while the user decides (app/services/hil/gate.py). A real model
# leaves it pending and ends its run asking; its closing waits for the approval's wake.
_PENDING_RESULT_RE = re.compile(r"^PENDING (?P<id>[^\s:]+):")
# Any wake that answers a pending approval: the yes ticket, or the verdict of a no, an
# expiry or a withdrawal (app/services/hil/ledger_decide.py), after which the run reports.
_APPROVAL_WAKE_RE = re.compile(r"APPROVAL_READY (?P<id>[^\s:]+):|DECISION (?P<verdict>[^\s=]+)=")
FINISH_TASK_TOOL = "finish_task"
ASK_FOR_APPROVAL_ARGS = {"result": "Waiting for your approval.", "outcome": "ask"}
# A run of a task ends with finish_task and a record of how it leaves the task; its brief
# carries one of these tags on a line of its own (app/constants/agents.py TASK_RUN_TAGS), the
# first when nothing else wakes the task, so the record must say when to look again.
_TASK_REARM_TAG = "<task_rearm>"
_TASK_RUN_TAGS = frozenset({_TASK_REARM_TAG, "<task_wakes_again>", "<task_stays>"})

_DIRECTIVE_OPEN_RE = re.compile(r"\[\[(tool|say|fail|wait|pace|narrate|react):")
_CLOSE = "]]"
# Consumes exactly one JSON value and reports where it ended, so a ``]]`` inside
# the value (a nested directive) cannot be mistaken for the closing delimiter.
_JSON_DECODER = json.JSONDecoder()

# Agent tiers frame internal payloads in XML-ish tags (see app/constants/agents.py
# ``wrap_agent_payload``). A real model reads those as quoted context, never as new
# commands — but a cancelled run's record and other notices echo the ORIGINAL
# request verbatim, ``[[tool:...]]`` directives and all. Only ``<user_interjection>``
# is the user genuinely speaking new work into a live run; every other tag is an
# echo whose directives must NOT be re-executed. Strip those blocks before parsing
# so the stub stops re-firing quoted work (phantom todos, a re-dispatched cancel).
USER_INTERJECTION_TAG = "user_interjection"
_ECHO_BLOCK_RE = re.compile(r"<([a-z][a-z0-9_]*)(?:\s[^>]*)?>.*?</\1>", re.DOTALL)


# compose_executor_brief lays the brief out as sections joined by a blank line:
# the user's request under this header, the task, the intent, then the definition
# of done. The front door forwards that request as the task word for word, so a
# quote the task restates is a second copy of the script the task already carries.
VERBATIM_REQUEST_HEADER = "Original request (verbatim):"
INTENT_SECTION_HEAD = "Outcome the user actually wants:"
DONE_SECTION_HEAD = "Definition of done"
_SECTION_BREAK = "\n\n"


def _strip_echoed_payloads(text: str) -> str:
    """Remove every internal-tag block except ``<user_interjection>``, and a restated request quote."""
    stripped = _ECHO_BLOCK_RE.sub(
        lambda m: m.group(0) if m.group(1) == USER_INTERJECTION_TAG else "", text
    )
    return _strip_restated_request(stripped)


def _strip_restated_request(text: str) -> str:
    """Drop the brief's request quote when the task section is that same request.

    Quote and task fill the span from the header to a section the brief appends after
    the task (the intent, else the definition of done; last_run and playbook are tag
    blocks, gone before this runs). The request may itself contain those section
    heads, so each head after the header is tried as the span's end, nearest first.
    """
    header_at = text.find(VERBATIM_REQUEST_HEADER)
    if header_at < 0:
        return text
    span_at = header_at + len(VERBATIM_REQUEST_HEADER)
    ends = sorted(
        {
            found
            for head in (INTENT_SECTION_HEAD, DONE_SECTION_HEAD)
            for found in _find_all(text, _SECTION_BREAK + head, span_at)
        }
    )
    for end in [*ends, len(text)]:
        cut = _restated_cut(text[span_at:end])
        if cut is not None:
            return text[:header_at] + text[span_at + cut :].lstrip()
    return text


def _find_all(text: str, needle: str, start: int) -> list[int]:
    found = text.find(needle, start)
    return [] if found < 0 else [found, *_find_all(text, needle, found + 1)]


def _restated_cut(span: str) -> int | None:
    """Return where the task starts when the span is one text twice, else None."""
    cut = span.find(_SECTION_BREAK)
    while cut >= 0:
        quote, task = span[:cut].strip(), span[cut:].strip()
        if quote and quote == task:
            return cut
        cut = span.find(_SECTION_BREAK, cut + len(_SECTION_BREAK))
    return None


def _is_interjection(text: str) -> bool:
    return text.lstrip().startswith(f"<{USER_INTERJECTION_TAG}")


class DirectiveError(ValueError):
    """A directive is present but malformed. Surfaced as HTTP 500 (fail loud)."""


@dataclass(frozen=True)
class ToolDirective:
    """One scripted [[tool:...]] call: the tool to emit and its arguments."""

    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class SayDirective:
    """The script's terminal [[say:...]] reply."""

    text: str


@dataclass(frozen=True)
class FailDirective:
    """The script's [[fail:...]] fault: the terminal call breaks with this message."""

    message: str


@dataclass(frozen=True)
class WaitDirective:
    """A [[wait:...]] hold on the step that follows it."""

    ms: int


@dataclass(frozen=True)
class PaceDirective:
    """A [[pace:...]] gap between the streamed words of the say text."""

    ms: int


@dataclass(frozen=True)
class NarrateDirective:
    """A [[narrate:...]] preamble the front door streams alongside its hand-off call."""

    text: str


@dataclass(frozen=True)
class ReactDirective:
    """A [[react:...]] reaction the front door answers the newest message with, instead of words."""

    emoji: str


Directive = (
    ToolDirective
    | SayDirective
    | FailDirective
    | WaitDirective
    | PaceDirective
    | NarrateDirective
    | ReactDirective
)


@dataclass(frozen=True)
class ToolCallResponse:
    """A tool call as the answer to one invocation, sent after ``delay_ms``, after any ``text``."""

    name: str
    args: dict[str, Any]
    delay_ms: int = 0
    text: str = ""
    pace_ms: int = 0


@dataclass(frozen=True)
class SayResponse:
    """Plain assistant text as the answer to one invocation; ``fail`` breaks the call after it."""

    text: str
    fail: str | None = None
    delay_ms: int = 0
    pace_ms: int = 0


Response = ToolCallResponse | SayResponse


def parse_directives(text: str) -> list[Directive]:
    """Parse ordered directives out of a single message's text.

    Scans opener-first: each directive is consumed whole before the search for
    the next one resumes, so an opener nested inside a directive's args is part
    of those args and never starts a directive of its own.
    """
    directives: list[Directive] = []
    directive: Directive | None
    pos = 0
    while (opener := _DIRECTIVE_OPEN_RE.search(text, pos)) is not None:
        if opener.group(1) == "say":
            directive, pos = _scan_say(text, opener.end())
        elif opener.group(1) == "fail":
            say, pos = _scan_say(text, opener.end())
            directive = FailDirective(message=say.text)
        elif opener.group(1) == "wait":
            ms, pos = _scan_ms(text, opener.end(), "wait")
            directive = WaitDirective(ms=ms)
        elif opener.group(1) == "pace":
            ms, pos = _scan_ms(text, opener.end(), "pace")
            directive = PaceDirective(ms=ms)
        elif opener.group(1) == "narrate":
            say, pos = _scan_say(text, opener.end())
            directive = NarrateDirective(text=say.text)
        elif opener.group(1) == "react":
            say, pos = _scan_say(text, opener.end())
            directive = ReactDirective(emoji=say.text.strip())
        else:
            directive, pos = _scan_tool(text, opener.end())
        if directive is None:
            # A quoted copy of a script: everything to the end of the JSON string
            # it sits in is that copy, the say and any bare directives included.
            pos = _end_of_quoted_string(text, pos)
            continue
        directives.append(directive)
    return directives


def _end_of_quoted_string(text: str, pos: int) -> int:
    """Index just past the unescaped quote that closes the JSON string ``pos`` is in."""
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
            continue
        if text[pos] == '"':
            return pos + 1
        pos += 1
    return pos


def _skip_space(text: str, pos: int) -> int:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def _scan_say(text: str, start: int) -> tuple[SayDirective, int]:
    """Say bodies are plain text: they end at the first ``]]``."""
    end = text.find(_CLOSE, start)
    if end < 0:
        raise DirectiveError(f"unterminated say directive: [[say:{text[start : start + 60]}")
    return SayDirective(text=text[start:end].strip()), end + len(_CLOSE)


def _scan_ms(text: str, start: int, kind: str) -> tuple[int, int]:
    """Read a timing directive's body: a whole, non-negative millisecond count."""
    body, end = _scan_say(text, start)
    if not body.text.isdigit():
        raise DirectiveError(
            f"{kind} directive needs whole milliseconds, got [[{kind}:{body.text}]]"
        )
    return int(body.text), end


#: How a directive looks once it has been embedded in a JSON string: its quotes
#: escaped. GAIA renders the previous run's recorded tool calls, the scripted
#: task text included, into the next run's context, so a run after the first
#: sees its own script quoted back this way. Nobody authors args as ``{\"``.
_QUOTED_ARGS_OPEN = '{\\"'


def _scan_tool(text: str, start: int) -> tuple[ToolDirective | None, int]:
    """Tool args end where their JSON value ends, not at the first ``]]``.

    ``None`` when the opener is a quoted copy of a directive rather than one:
    the scan resumes after the opener, and the copy stays plain text.
    """
    cursor = start
    while cursor < len(text) and not text[cursor].isspace() and not text.startswith(_CLOSE, cursor):
        cursor += 1
    name = text[start:cursor]
    if not name:
        raise DirectiveError(f"tool directive missing a name: [[tool:{text[start : start + 60]}")

    cursor = _skip_space(text, cursor)
    if text.startswith(_CLOSE, cursor):
        return ToolDirective(name=name, args={}), cursor + len(_CLOSE)
    if text.startswith(_QUOTED_ARGS_OPEN, cursor):
        return None, cursor

    try:
        args, cursor = _JSON_DECODER.raw_decode(text, cursor)
    except json.JSONDecodeError as exc:
        raise DirectiveError(
            f"tool directive '{name}' has invalid JSON args: {text[cursor : cursor + 120]!r} ({exc})"
        ) from exc
    if not isinstance(args, dict):
        raise DirectiveError(f"tool directive '{name}' args must be a JSON object, got {args!r}")

    cursor = _skip_space(text, cursor)
    if not text.startswith(_CLOSE, cursor):
        raise DirectiveError(
            f"unterminated tool directive '{name}': expected ']]' after its JSON args, "
            f"found {text[cursor : cursor + 60]!r}"
        )
    return ToolDirective(name=name, args=args), cursor + len(_CLOSE)


def message_text(message: dict[str, Any]) -> str:
    """Flatten a chat message's content to text.

    Content is usually a plain string but the OpenAI wire format also allows a
    list of typed content blocks; concatenate their text parts.
    """
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            cast("str", block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "".join(parts)
    return ""


def unanswered_tool_calls(messages: Sequence[dict[str, Any]]) -> list[str]:
    """Ids of assistant tool calls no tool message answers: a thread a real provider rejects.

    OpenAI and OpenRouter refuse such a request (400 "No tool output found for
    function call"), so the stub refuses it too, or a run that leaves a call open
    would pass under sim and break every later turn in production.
    """
    answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
    return [
        call["id"]
        for message in messages
        if message.get("role") == "assistant"
        for call in message.get("tool_calls") or []
        if isinstance(call, dict) and call.get("id") and call["id"] not in answered
    ]


def _last_user_index(messages: Sequence[dict[str, Any]]) -> int | None:
    for idx in range(len(messages) - 1, -1, -1):
        if messages[idx].get("role") == "user":
            return idx
    return None


def _script_message_index(messages: Sequence[dict[str, Any]]) -> int | None:
    """Index of the newest user message carrying directives.

    The agent graph injects context slots (dynamic context, todos, time) as
    trailing user-role messages, so the LAST user message is often not the one
    a test scripted. A malformed directive raises here — fail loud."""
    for idx in range(len(messages) - 1, -1, -1):
        message = messages[idx]
        if message.get("role") == "user" and parse_directives(
            _strip_echoed_payloads(message_text(message))
        ):
            return idx
    return None


def _emitted_tool_names(messages: Sequence[dict[str, Any]]) -> list[str]:
    """Ordered tool-call names from assistant messages, flattened; the stub's own approval asks are left out."""
    names: list[str] = []
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            name = function.get("name")
            if name and not _is_stub_ask(name, function.get("arguments")):
                names.append(name)
    return names


def _is_stub_ask(name: str, arguments: str | None) -> bool:
    """Whether a call is the ask the stub ends a run with while an approval waits: no scripted step."""
    called: object = name
    args: object = json.loads(arguments or "{}")
    if name == EXECUTE_TOOL:
        wrapped = cast("dict[str, object]", args)
        called, args = wrapped.get("tool_name"), wrapped.get("data")
    return called == FINISH_TASK_TOOL and args == ASK_FOR_APPROVAL_ARGS


def _retrieved_tool_names(messages: Sequence[dict[str, Any]]) -> set[str]:
    """Every name an emitted retrieve_tools call asked to bind."""
    names: set[str] = set()
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            if function.get("name") == RETRIEVE_TOOLS_TOOL:
                args = json.loads(function.get("arguments") or "{}")
                names.update(args.get("exact_tool_names") or [])
    return names


def _cursor(
    tool_dirs: Sequence[ToolDirective],
    emitted: Sequence[str],
    available_tools: frozenset[str],
) -> int:
    """How many tool directives are already satisfied by the emitted turns."""
    di = 0
    for name in emitted:
        if di >= len(tool_dirs):
            break
        cur = tool_dirs[di]
        forwarding = cur.name not in available_tools and CALL_EXECUTOR_TOOL in available_tools
        if name == CALL_EXECUTOR_TOOL and forwarding:
            # One forwarding hand-off covers every consecutive executor-tool directive.
            while (
                di < len(tool_dirs)
                and tool_dirs[di].name not in available_tools
                and CALL_EXECUTOR_TOOL in available_tools
            ):
                di += 1
        elif name == RETRIEVE_TOOLS_TOOL:
            # Binding plumbing, not a scripted action — never advances the script.
            continue
        else:
            di += 1
    return di


def _work_primary_index(messages: Sequence[dict[str, Any]]) -> int | None:
    """Newest non-interjection user message carrying directives — the current task.

    Newest, not first: an executor thread persists per conversation, so a later
    run's context still holds earlier runs' tasks. The task in flight is the most
    recent genuine (non-interjection, echo-stripped) instruction; steers for it
    arrive after it."""
    for idx in range(len(messages) - 1, -1, -1):
        message = messages[idx]
        if message.get("role") != "user":
            continue
        text = message_text(message)
        if _is_interjection(text) or _APPROVAL_TICKET_RE.search(text):
            continue
        if parse_directives(_strip_echoed_payloads(text)):
            return idx
    return None


@dataclass(frozen=True)
class _Script:
    """A script split into its tool steps and its closing, each step with the wait before it."""

    tools: list[ToolDirective]
    tool_waits: list[int]
    closing: list[Directive]
    final_wait: int


def _script(directives: Sequence[Directive]) -> _Script:
    tools: list[ToolDirective] = []
    tool_waits: list[int] = []
    closing: list[Directive] = []
    pending_wait = 0
    for directive in directives:
        if isinstance(directive, WaitDirective):
            pending_wait += directive.ms
        elif isinstance(directive, ToolDirective):
            tools.append(directive)
            tool_waits.append(pending_wait)
            pending_wait = 0
        else:
            closing.append(directive)
    return _Script(tools, tool_waits, closing, pending_wait)


def _collect_work_directives(
    messages: Sequence[dict[str, Any]],
) -> tuple[_Script, int | None]:
    """Collect the current task's directives PLUS every steer folded into its run.

    A run works through the whole plan — the original tool directives and each
    ``<user_interjection>`` the drain hook injected, in order, each once — then
    the final say. This is what lets a burst of steers all land in one run and
    the plan survive a mid-run steer (a real model keeps its plan; the old
    "newest scripted message wins" made the stub drop it)."""
    primary_idx = _work_primary_index(messages)
    if primary_idx is None:
        return _script([]), None
    genuine: list[Directive] = list(
        parse_directives(_strip_echoed_payloads(message_text(messages[primary_idx])))
    )
    for message in messages[primary_idx + 1 :]:
        if message.get("role") != "user":
            continue
        text = message_text(message)
        # An approval's wake reaches a live run as an interjection and an ended one as its own message.
        ticket = _APPROVAL_TICKET_RE.search(text)
        if ticket is not None:
            genuine.extend(
                _redeemed(ticket["id"], text, parse_directives(_strip_echoed_payloads(text)))
            )
        elif _is_interjection(text):
            genuine.extend(parse_directives(_strip_echoed_payloads(text)))
    return _script(genuine), primary_idx


def _redeemed(approval_id: str, ticket: str, change: list[Directive]) -> list[Directive]:
    """Redeem an approval's wake: run the approved call, or redo it with the change.

    A plain yes runs the stored call through execute(approve). A yes with a change
    carries the user's words, which script the redone calls: each runs through
    execute with amends naming the approval, as the ticket asks.
    """
    if _PLAIN_REDEEM_MARK in ticket:
        return [
            ToolDirective(
                name=EXECUTE_TOOL,
                args={
                    "task_description": "Run the approved call",
                    "tool_name": APPROVE_TOOL,
                    "data": {"id": approval_id},
                },
            )
        ]
    return [
        ToolDirective(
            name=EXECUTE_TOOL,
            args={
                "task_description": f"Run {d.name} with the change",
                "tool_name": d.name,
                "data": d.args,
                "amends": approval_id,
            },
        )
        if isinstance(d, ToolDirective)
        else d
        for d in change
    ]


def _terminal(script: _Script) -> SayResponse:
    """Resolve the script's last word: its say text, broken by its fail directive if it has one."""
    closing = script.closing
    say = next((d for d in reversed(closing) if isinstance(d, SayDirective)), None)
    fail = next((d for d in reversed(closing) if isinstance(d, FailDirective)), None)
    pace = next((d for d in reversed(closing) if isinstance(d, PaceDirective)), None)
    delay_ms, pace_ms = script.final_wait, pace.ms if pace is not None else 0
    if fail is not None:
        text = say.text if say is not None else ""
        return SayResponse(text, fail=fail.message, delay_ms=delay_ms, pace_ms=pace_ms)
    text = say.text if say is not None else DEFAULT_REPLY
    return SayResponse(text, delay_ms=delay_ms, pace_ms=pace_ms)


def _scripts_front_door(script: _Script) -> bool:
    """Whether the closing scripts the front door's own turn: a reply it breaks."""
    return any(isinstance(d, FailDirective) for d in script.closing)


def _narration(script: _Script) -> dict[str, Any]:
    """Return the preamble a front-door hand-off streams, paced like the reply; empty without one."""
    narrate = next((d for d in script.closing if isinstance(d, NarrateDirective)), None)
    if narrate is None:
        return {}
    pace = next((d for d in reversed(script.closing) if isinstance(d, PaceDirective)), None)
    return {"text": narrate.text, "pace_ms": pace.ms if pace is not None else 0}


def _awaiting_approval(tail: Sequence[dict[str, Any]]) -> bool:
    """Whether a call this run made waits on the user's decision with no wake for it yet."""
    pending = {
        found["id"]
        for message in tail
        if message.get("role") == "tool"
        and (found := _PENDING_RESULT_RE.match(message_text(message))) is not None
    }
    woken = {
        found["id"] or found["verdict"]
        for message in tail
        if message.get("role") == "user"
        for found in _APPROVAL_WAKE_RE.finditer(message_text(message))
    }
    return bool(pending - woken)


def _resolve_work(messages: Sequence[dict[str, Any]], available_tools: frozenset[str]) -> Response:
    """Executor/subagent tier: aggregate the task + its steers, emit the next step."""
    script, primary_idx = _collect_work_directives(messages)
    tail = messages[primary_idx + 1 :] if primary_idx is not None else messages
    tool_dirs, tool_waits = script.tools, script.tool_waits
    if _awaiting_approval(tail):
        ask = ToolDirective(name=FINISH_TASK_TOOL, args=ASK_FOR_APPROVAL_ARGS)
        tool_dirs, tool_waits = [*tool_dirs, ask], [*tool_waits, 0]
    di = _cursor(tool_dirs, _emitted_tool_names(tail), available_tools)
    if di < len(tool_dirs):
        nxt = tool_dirs[di]
        wait = tool_waits[di]
        if nxt.name not in available_tools:
            # retrieve_tools decides: internal tools bind, integration tools come
            # back as schema docs and stay unbound — those run through execute.
            retrieved = nxt.name in _retrieved_tool_names(tail)
            if RETRIEVE_TOOLS_TOOL in available_tools and not retrieved:
                return ToolCallResponse(
                    name=RETRIEVE_TOOLS_TOOL,
                    args={"query": nxt.name, "exact_tool_names": [nxt.name]},
                )
            if EXECUTE_TOOL in available_tools:
                return ToolCallResponse(
                    name=EXECUTE_TOOL,
                    args={
                        "task_description": f"Run {nxt.name}",
                        "tool_name": nxt.name,
                        "data": nxt.args,
                    },
                    delay_ms=wait,
                )
        return ToolCallResponse(name=nxt.name, args=nxt.args, delay_ms=wait)
    closing = _terminal(script)
    brief = message_text(messages[primary_idx]) if primary_idx is not None else ""
    tags = _TASK_RUN_TAGS.intersection(line.strip() for line in brief.splitlines())
    if not tags or closing.fail is not None or FINISH_TASK_TOOL not in available_tools:
        return closing
    record = {"log": closing.text, "now_true": closing.text}
    if _TASK_REARM_TAG in tags:
        record["check_again"] = "1d"
    return ToolCallResponse(
        name=FINISH_TASK_TOOL,
        args={"result": closing.text, "outcome": "schedule", "record": record},
        delay_ms=closing.delay_ms,
    )


def _resolve_comms(messages: Sequence[dict[str, Any]], available_tools: frozenset[str]) -> Response:
    """Front-door tier: forward / cancel the newest genuine instruction this turn.

    One user message per comms turn (each steer is its own request), so newest —
    not aggregated. Echo-stripping keeps comms from forwarding a quoted
    ``<executor_cancelled>`` record as if it were fresh work."""
    latest = _script_message_index(messages)
    if latest is None:
        return SayResponse(DEFAULT_REPLY)

    task_text = _LEADING_HANDLE_RE.sub(
        "", _strip_echoed_payloads(message_text(messages[latest])), count=1
    )
    script = _script(parse_directives(task_text))
    tool_dirs = script.tools

    emitted = _emitted_tool_names(messages[latest + 1 :])
    di = _cursor(tool_dirs, emitted, available_tools)
    handles = _open_handles(messages)
    if di >= len(tool_dirs) and CALL_EXECUTOR_TOOL in emitted and not _scripts_front_door(script):
        return ToolCallResponse(name=STAY_SILENT_TOOL, args=HAND_OFF_SILENCE_ARGS)
    if di < len(tool_dirs):
        nxt = tool_dirs[di]
        # Only the executor tier runs a tool itself, so the execute/retrieve
        # fallbacks live in _resolve_work. Comms forwards and is done.
        if nxt.name not in available_tools and CALL_EXECUTOR_TOOL in available_tools:
            return ToolCallResponse(
                name=CALL_EXECUTOR_TOOL,
                args={"task": task_text, **SCRIPTED_HAND_OFF_ARGS, "for_messages": handles},
                **_narration(script),
            )
        args = nxt.args
        if nxt.name == CALL_EXECUTOR_TOOL and "for_messages" not in args:
            # A scripted hand-off names the messages it takes, as comms is told to.
            args = {**args, "for_messages": handles}
        return ToolCallResponse(name=nxt.name, args=args, delay_ms=script.tool_waits[di])
    reaction = next((d for d in script.closing if isinstance(d, ReactDirective)), None)
    if reaction is not None and handles and REACT_TOOL in available_tools:
        return ToolCallResponse(
            name=REACT_TOOL,
            args={"emoji": reaction.emoji, "message_id": handles[-1]},
            delay_ms=script.final_wait,
        )
    return _naming(_terminal(script), handles, available_tools)


def _open_handles(messages: Sequence[dict[str, Any]]) -> list[int]:
    """Return the handles of the user's messages since the model last spoke, oldest first."""
    last_assistant = max(
        (i for i, message in enumerate(messages) if message.get("role") == "assistant"),
        default=-1,
    )
    return [
        int(first or second)
        for message in messages[last_assistant + 1 :]
        if message.get("role") == "user"
        for first, second in _HANDLE_RE.findall(message_text(message))
    ]


def _naming(reply: SayResponse, handles: list[int], available_tools: frozenset[str]) -> Response:
    """Return the reply as words beside an answered call naming handles, as comms is told to."""
    if reply.fail is not None or not handles or ANSWERED_TOOL not in available_tools:
        return reply
    return ToolCallResponse(
        name=ANSWERED_TOOL,
        args={"message_ids": handles},
        delay_ms=reply.delay_ms,
        text=reply.text,
        pace_ms=reply.pace_ms,
    )


# Payloads a tier hands the next one to re-voice: a run's result, never a context slot.
_RESULT_PAYLOAD_RE = re.compile(
    r"<(?P<tag>executor_result|executor_error)(?:\s[^>]*)?>\n?(?P<body>.*?)\n?</(?P=tag)>",
    re.DOTALL,
)


# The conversation step's note for finished work (WORK_DONE_NOTE / WORK_UNFINISHED_NOTE in
# apps/api/app/constants/conversation.py): its report is the result to re-voice.
_WORK_NOTE_RE = re.compile(
    r"^\[Background work (?:finished|ended \w+)\. The user has not seen this(?: result)? yet, "
    r"so (?:report it|tell them) in your reply: (?P<body>.*)\]$",
    re.DOTALL,
)


def _result_echo(messages: Sequence[dict[str, Any]]) -> SayResponse | None:
    """Return the newest result payload handed over after the newest script, as the reply."""
    scripted = _script_message_index(messages)
    for idx in range(len(messages) - 1, -1, -1):
        if scripted is not None and idx <= scripted:
            return None
        message = messages[idx]
        if message.get("role") != "user":
            continue
        text = message_text(message)
        found = _RESULT_PAYLOAD_RE.search(text) or _WORK_NOTE_RE.match(text.strip())
        if found is not None:
            return SayResponse(found.group("body").strip())
    return None


def resolve_response(
    messages: Sequence[dict[str, Any]],
    available_tools: frozenset[str] = frozenset(),
) -> Response:
    """Pick the next scripted action for this invocation (stateless).

    A result handed to this tier after its script is re-voiced word for word.
    Otherwise the front door (``call_executor`` bound) forwards/cancels the newest
    instruction; the tier that runs work aggregates the task and every steer
    folded into its run."""
    echoed = _result_echo(messages)
    if echoed is not None:
        return echoed
    if CALL_EXECUTOR_TOOL in available_tools:
        return _resolve_comms(messages, available_tools)
    return _resolve_work(messages, available_tools)


@dataclass(frozen=True)
class ChatRequest:
    """The fields of an OpenAI-compatible chat-completions request the stub needs."""

    model: str
    messages: list[dict[str, Any]]
    stream: bool
    available_tools: frozenset[str] = field(default_factory=frozenset)


def parse_request(body: dict[str, Any]) -> ChatRequest:
    """Read the model, messages, stream flag and bound tool names off a chat-completions body."""
    tool_names = {
        (tool.get("function") or {}).get("name")
        for tool in body.get("tools") or []
        if isinstance(tool, dict)
    }
    return ChatRequest(
        model=body.get("model") or "llm-stub",
        messages=list(body.get("messages") or []),
        stream=bool(body.get("stream")),
        available_tools=frozenset(name for name in tool_names if name),
    )


#: The Responses API's text content parts; an image or a file carries no script.
_RESPONSES_TEXT_PARTS = frozenset({"input_text", "output_text"})


def _responses_message(item: object) -> dict[str, Any]:
    """One Responses input item as a chat message: its role and its text parts joined."""
    if not isinstance(item, dict):
        raise DirectiveError(f"unsupported Responses input item: {item!r}")
    content = item.get("content")
    if isinstance(content, list):
        content = "".join(
            cast("str", part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") in _RESPONSES_TEXT_PARTS
        )
    return {"role": item.get("role", "user"), "content": content or ""}


def parse_responses_request(body: dict[str, Any]) -> ChatRequest:
    """Read a Responses API body as the chat request it scripts; instructions are never a script."""
    raw_input = body.get("input")
    if isinstance(raw_input, str):
        messages = [{"role": "user", "content": raw_input}]
    else:
        messages = [_responses_message(item) for item in raw_input or []]
    tool_names = {tool.get("name") for tool in body.get("tools") or [] if isinstance(tool, dict)}
    return ChatRequest(
        model=body.get("model") or "llm-stub",
        messages=messages,
        stream=bool(body.get("stream")),
        available_tools=frozenset(name for name in tool_names if name),
    )


def resolve_text_response(
    messages: Sequence[dict[str, Any]], available_tools: frozenset[str] = frozenset()
) -> SayResponse:
    """Resolve a Responses API call, which the stub answers with text alone.

    Nothing in GAIA calls a Responses model with tools, so a scripted tool call
    there is an authoring error the stub refuses rather than invent a wire shape for.
    """
    response = resolve_response(messages, available_tools)
    if isinstance(response, ToolCallResponse):
        raise DirectiveError(
            f"the Responses route scripts say/fail only, got a call to {response.name!r}"
        )
    return response
