"""Decision moments: every point in a recorded run where the worker had to choose its next step.

A moment is the exact model request of that point, plus what the run that passed did from there.
Replaying one costs a fraction of a cent, where a whole question costs cents and minutes.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, override

#: A request with at least this many tools is the worker's; helpers and side jobs carry fewer.
_WORKER_MIN_TOOLS = 15
_VERBATIM = "Original request (verbatim):\n"
_ARGS_SHOWN = 400

Item = dict[str, Any]
Body = dict[str, Any]


@dataclass(frozen=True)
class Action:
    """One thing a step did: a tool by its real name with its arguments, or words to the user."""

    name: str
    args: str

    @override
    def __str__(self) -> str:
        return f"{self.name}({self.args[:_ARGS_SHOWN]})"


@dataclass(frozen=True)
class Moment:
    """A point in a run that passed: the request as sent, and what that run did from there."""

    id: str
    case_id: str
    request: str
    body: Body
    chosen: tuple[Action, ...]
    rest: tuple[Action, ...]
    answer: str


def actions_of(items: Iterable[Mapping[str, Any]]) -> tuple[Action, ...]:
    """Return what a reply does: its calls, an execute call under the tool it runs, then its words."""
    found: list[Action] = []
    for item in items:
        if item.get("type") == "function_call":
            name, args = str(item["name"]), str(item["arguments"])
            if name == "execute":
                given = json.loads(args or "{}")
                name = str(given.get("tool_name") or name)
                args = json.dumps(given.get("data") or {}, sort_keys=True)
            found.append(Action(name, args))
        elif item.get("type") == "message" and item.get("role", "assistant") == "assistant":
            content = item.get("content")
            text = (
                content
                if isinstance(content, str)
                else " ".join(str(part.get("text", "")) for part in content or [])
            )
            if text.strip():
                found.append(Action("say", text.strip()))
    return tuple(found)


def load_moments(wire: Path, journal: Path) -> list[Moment]:
    """Return every worker moment of the journal's passed cases found in a wire recording."""
    passed = [row for row in _rows(journal) if row.get("status") == "passed"]
    bodies = [body for row in _rows(wire) if _is_worker(body := row["body"])]
    by_start: dict[str, list[Body]] = {}
    for body in bodies:
        by_start.setdefault(_request_of(body), []).append(body)
    moments: dict[str, Moment] = {}
    for request, runs in by_start.items():
        case = next((row for row in passed if _asked(row, request)), None)
        if case is None:
            continue
        for body in runs:
            after = max((_continuation(body, other) for other in runs), key=len)
            if not after:
                continue
            step = _first_reply(after)
            moment = Moment(
                id=_digest(body["input"]),
                case_id=str(case["case_id"]).split("#")[0],
                request=request,
                body=body,
                chosen=actions_of(step),
                rest=actions_of(after),
                answer=str(case.get("text") or ""),
            )
            moments.setdefault(moment.id, moment)
    return list(moments.values())


def _rows(path: Path) -> list[dict[str, Any]]:
    with path.open() as lines:
        return [json.loads(line) for line in lines if line.strip()]


def _is_worker(body: Body) -> bool:
    return len(body.get("tools", [])) >= _WORKER_MIN_TOOLS and any(
        tool.get("name") == "finish_task" for tool in body["tools"]
    )


def _request_of(body: Body) -> str:
    """Return the newest request the worker was handed, in the user's words."""
    asked = [_text(item) for item in body["input"] if item.get("role") == "user"]
    verbatim = [text.split(_VERBATIM, 1)[1] for text in asked if _VERBATIM in text]
    return verbatim[-1].split("\n\n", 1)[0].strip() if verbatim else ""


def _asked(row: Mapping[str, Any], request: str) -> bool:
    said = [m["content"] for m in row.get("messages") or [] if m.get("role") == "user"]
    return bool(request) and any(request in str(words) for words in said)


def _text(item: Mapping[str, Any]) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(str(part.get("text", "")) for part in content or [])


def _continuation(body: Body, other: Body) -> Sequence[Item]:
    """Return what other's thread holds beyond body's; empty when it is not the same thread."""
    size = len(body["input"])
    longer: list[Item] = other["input"]
    return longer[size:] if len(longer) > size and longer[:size] == body["input"] else []


def _first_reply(after: Sequence[Item]) -> list[Item]:
    reply: list[Item] = []
    for item in after:
        if item.get("type") in {"function_call_output", "additional_tools"} or (
            item.get("role") in {"user", "system", "developer"}
        ):
            break
        reply.append(item)
    return reply


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:12]
