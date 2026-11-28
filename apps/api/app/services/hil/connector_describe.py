"""Describe a run_connector call in plain words: what it does, the facts that matter, the command last.

The argv alone says which kind of call it is: METHOD /path is REST, -c or -e is an SDK
script, anything else is a CLI's subcommands and flags. The exact command is kept as
the last detail, behind the card's details toggle.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import pairwise
import json
import re

from pydantic import BaseModel, ConfigDict

from app.constants.hil_descriptions import (
    HIL_DEFAULT_ASK,
    HIL_DEFAULT_CONFIRM,
    HIL_DESCRIPTION_MAX_DETAILS,
    HIL_DESCRIPTION_VALUE_CHARS,
)
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.services.connectors.commands import subcommand_words
from app.services.hil.phrasing import capitalise, humanise_key, preview
from app.utils.general_utils import clip_text

_REST_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"})
_METHOD_VERB = {
    "GET": "read",
    "HEAD": "read",
    "OPTIONS": "read",
    "POST": "create",
    "PUT": "update",
    "PATCH": "update",
    "DELETE": "delete",
}
# Creating one of these sends it: POST /emails sends an email, it doesn't save one.
_SENT_RESOURCES = frozenset({"email", "message", "sms", "notification", "invitation", "invite"})
_SCRIPT_FLAGS = frozenset({"-c", "-e"})
# A message's body sits behind the details toggle however short it is.
_CONTENT_KEYS = frozenset({"html", "text", "body", "content"})
_CONTENT_LABEL = "Message"
_REST_JSON_FLAG = "--json"
_REST_QUERY_FLAG = "--query"
_VERSION_SEGMENT = re.compile(r"^v\d+$")
_COMMAND_LABEL = "Command"
_SCRIPT_LABEL = "Script"
_SCRIPT_PHRASE = "run a script"
_COMMAND_PHRASE = "run a command"
_COMMAND_CHARS = 400


class _ConnectorCallArgs(BaseModel):
    """The run_connector arguments the description reads."""

    model_config = ConfigDict(extra="ignore")

    argv: list[str] = []


@dataclass(frozen=True)
class _Reading:
    """One call read as words: the verb phrase and the facts shown under it."""

    phrase: str
    facts: list[ApprovalDetail]
    # The exact call, last and collapsed: the command line, or a script's own code.
    exact_label: str
    exact: str


def describe_connector_call(
    args: Mapping[str, object], connector: str | None
) -> ApprovalDescription:
    """Describe a connector call by what it does on the connector the user named."""
    argv = _ConnectorCallArgs.model_validate(args).argv
    reading = _read(argv)
    place = f" with {connector}" if connector else ""
    phrase = f"{reading.phrase}{place}"
    details = reading.facts[:HIL_DESCRIPTION_MAX_DETAILS]
    if reading.exact:
        details.append(
            ApprovalDetail(
                label=reading.exact_label,
                value=clip_text(reading.exact, _COMMAND_CHARS),
                expandable=True,
                code=True,
            )
        )
    return ApprovalDescription(
        action=capitalise(phrase),
        headline=capitalise(phrase),
        question=f"{HIL_DEFAULT_ASK} {phrase}?",
        confirm=HIL_DEFAULT_CONFIRM,
        details=details,
        covers_call=bool(reading.exact),
    )


def _read(argv: list[str]) -> _Reading:
    if argv[:1] and argv[0] in _SCRIPT_FLAGS:
        return _Reading(_SCRIPT_PHRASE, [], _SCRIPT_LABEL, " ".join(argv[1:]))
    if len(argv) >= 2 and argv[0].upper() in _REST_METHODS and argv[1].startswith("/"):
        phrase, facts = _read_rest(argv[0].upper(), argv[1], argv[2:])
    else:
        phrase, facts = _read_cli(argv)
    return _Reading(phrase, facts, _COMMAND_LABEL, " ".join(argv))


def _read_rest(method: str, path: str, options: list[str]) -> tuple[str, list[ApprovalDetail]]:
    segments = [s for s in path.split("?", 1)[0].split("/") if s and not _VERSION_SEGMENT.match(s)]
    nouns = [s for s in segments if not _is_id(s)]
    facts: list[ApprovalDetail] = []
    verb = _METHOD_VERB[method]
    # POST /emails/{id}/cancel acts on the email: the last word is the verb.
    if method == "POST" and len(segments) >= 3 and _is_id(segments[-2]) and len(nouns) >= 2:
        verb, nouns = nouns[-1], nouns[:-1]
    noun = _singular(nouns[-1]) if nouns else ""
    if verb == "create" and noun in _SENT_RESOURCES:
        verb = "send"
    ids = [s for s in segments if _is_id(s)]
    if ids and noun:
        facts.append(ApprovalDetail(label=capitalise(noun), value=ids[-1]))
    facts.extend(_rest_option_facts(options))
    phrase = f"{verb} {_with_article(noun)}" if noun else f"{verb} {path}"
    return phrase, facts


def _rest_option_facts(options: list[str]) -> list[ApprovalDetail]:
    facts: list[ApprovalDetail] = []
    for flag, value in pairwise(options):
        if flag == _REST_QUERY_FLAG and "=" in value:
            key, item = value.split("=", 1)
            facts.append(_fact(key, item))
        elif flag == _REST_JSON_FLAG:
            facts.extend(_body_facts(value))
    return facts


def _body_facts(body: str) -> list[ApprovalDetail]:
    try:
        parsed: object = json.loads(body)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, dict):
        return []
    facts = [_fact(key, text) for key, value in parsed.items() if (text := _scalar_text(value))]
    # Short facts first: the long ones (a message body) sit behind the details toggle.
    return sorted(facts, key=lambda fact: fact.expandable)


def _read_cli(argv: list[str]) -> tuple[str, list[ApprovalDetail]]:
    words = subcommand_words(argv)
    if not words:
        phrase = _COMMAND_PHRASE
    elif len(words) == 1:
        phrase = f"run {words[0]}"
    else:
        phrase = f"{words[-1]} {_with_article(_singular(' '.join(words[:-1])))}"
    return phrase, _flag_facts(argv)


def _flag_facts(argv: list[str]) -> list[ApprovalDetail]:
    facts: list[ApprovalDetail] = []
    for index, arg in enumerate(argv):
        if not arg.startswith("--"):
            continue
        if "=" in arg:
            key, value = arg[2:].split("=", 1)
            facts.append(_fact(key, value))
        elif index + 1 < len(argv) and not argv[index + 1].startswith("-"):
            facts.append(_fact(arg[2:], argv[index + 1]))
    return facts


def _fact(key: str, value: str) -> ApprovalDetail:
    if key.lower() in _CONTENT_KEYS:
        return ApprovalDetail(label=_CONTENT_LABEL, value=preview(value), expandable=True)
    if len(value) > HIL_DESCRIPTION_VALUE_CHARS:
        return ApprovalDetail(label=humanise_key(key), value=preview(value), expandable=True)
    return ApprovalDetail(label=humanise_key(key), value=value)


def _scalar_text(value: object) -> str:
    """Return a body value as text when it reads as one: a string, a number, or a list of those."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, str | int | float):
        return str(value)
    if isinstance(value, list) and value and all(isinstance(v, str | int | float) for v in value):
        return ", ".join(str(v) for v in value)
    return ""


def _is_id(segment: str) -> bool:
    return any(char.isdigit() for char in segment) or segment.startswith("{")


def _singular(noun: str) -> str:
    noun = noun.replace("_", " ").replace("-", " ")
    if noun.endswith("ies"):
        return f"{noun[:-3]}y"
    if noun.endswith("sses"):
        return noun[:-2]
    if noun.endswith("s") and not noun.endswith("ss"):
        return noun[:-1]
    return noun


def _with_article(noun: str) -> str:
    return f"{'an' if noun[:1] in 'aeiou' else 'a'} {noun}"
