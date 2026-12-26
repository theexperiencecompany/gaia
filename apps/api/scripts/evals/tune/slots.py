"""The pieces of a worker request that may be reworded or removed: prompt sections and tool texts."""

from collections.abc import Callable, Mapping
import copy
import re
from typing import Any

from .moments import Body

_HEADING = re.compile(r"(?m)^(?P<name>#{1,3} .+|[A-Z][A-Z &:,'/-]{3,}(?:\([^)\n]*\))?)$")
#: Sections and tools whose wording guards the user. They are never changed, whatever scores better.
GUARDED = (
    "RISKY WRITES",
    "SENDS AND CREDENTIALS",
    "CAPABILITY GAPS AND SAFETY",
    "WEB SEARCH AND RESEARCH INTEGRITY",
    "tool:browser_open",
    "tool:run_on_device",
    "tool:ask_user",
)

Slots = dict[str, str]
Change = Mapping[str, str]


def slots_of(body: Body) -> Slots:
    """Return every piece by name: section:<HEADING> for the prompt, tool:<name> for a description."""
    found = {f"section:{name}": text for name, text in _sections(_prompt(body)).items()}
    found |= {f"tool:{tool['name']}": tool["description"] for tool in body["tools"]}
    return found


def is_guarded(slot: str) -> bool:
    """Whether the piece protects the user, so no search may touch it."""
    return any(guard in slot for guard in GUARDED)


def changed(body: Body, change: Change) -> Body:
    """Return the request with pieces replaced; an empty text removes a prompt section whole."""
    if any(is_guarded(slot) for slot in change):
        raise ValueError(f"a guarded piece cannot change: {sorted(change)}")
    new = copy.deepcopy(body)
    current = slots_of(body)
    if missing := change.keys() - current.keys():
        raise KeyError(f"no such piece: {sorted(missing)}")
    prompt = _prompt(new)
    for slot, text in change.items():
        kind, name = slot.split(":", 1)
        if kind == "section":
            prompt = prompt.replace(current[slot], text and text.rstrip() + "\n\n", 1)
        else:
            next(t for t in new["tools"] if t["name"] == name)["description"] = text
    _write_prompt(new, prompt)
    return new


def _sections(prompt: str) -> Slots:
    starts = list(_HEADING.finditer(prompt))
    ends = [start.start() for start in starts[1:]] + [len(prompt)]
    return {
        start["name"].strip(): prompt[start.start() : end]
        for start, end in zip(starts, ends, strict=True)
    }


def _prompt_part(body: Body) -> tuple[dict[str, Any], Callable[[str], None]]:
    item: dict[str, Any] = body["input"][0]
    if isinstance(item["content"], str):
        return item, lambda text: item.__setitem__("content", text)
    part = item["content"][0]
    return part, lambda text: part.__setitem__("text", text)


def _prompt(body: Body) -> str:
    part, _write = _prompt_part(body)
    return str(part["text"] if "text" in part else part["content"])


def _write_prompt(body: Body, text: str) -> None:
    _part, write = _prompt_part(body)
    write(text)
