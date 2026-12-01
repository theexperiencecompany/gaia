"""Describe a run_connector call in plain words: what it does, the facts that matter, the command last.

The call plan says which kind of call it is: a REST request, an SDK script, or a CLI's
subcommands and flags. The exact command is kept as the last detail, behind the card's
details toggle.
"""

from dataclasses import dataclass
from itertools import pairwise
import json
import re

from app.constants.hil_descriptions import (
    HIL_DEFAULT_ASK,
    HIL_DEFAULT_CONFIRM,
    HIL_DESCRIPTION_MAX_DETAILS,
    HIL_DESCRIPTION_VALUE_CHARS,
)
from app.models.connector_models import ConnectorKind
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.services.connectors.commands import CallPlan, subcommand_words
from app.services.hil.phrasing import capitalise, humanise_key, is_hidden_key, preview
from app.utils.general_utils import clip_text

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
_TIME_LABEL = "Time limit"
_SECONDS_PER_MINUTE = 60


@dataclass(frozen=True)
class _Reading:
    """One call read as words: the verb phrase and the facts shown under it."""

    phrase: str
    facts: list[ApprovalDetail]
    # The exact call, last and collapsed: the command line, or a script's own code.
    exact_label: str
    exact: str


def describe_connector_call(plan: CallPlan, connector: str) -> ApprovalDescription:
    """Describe a connector call by what it does on the connector the user named."""
    reading = _read(plan)
    phrase = f"{reading.phrase} with {connector}"
    details = reading.facts[:HIL_DESCRIPTION_MAX_DETAILS]
    if plan.runs_long:
        details.insert(0, ApprovalDetail(label=_TIME_LABEL, value=_time_limit(plan)))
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


def _time_limit(plan: CallPlan) -> str:
    """Say how long a call may run, in whole minutes once it is at least one."""
    minutes, seconds = divmod(plan.timeout_seconds, _SECONDS_PER_MINUTE)
    if minutes == 0 or seconds:
        return f"up to {plan.timeout_seconds} seconds"
    return f"up to {minutes} min"


def _read(plan: CallPlan) -> _Reading:
    args = list(plan.args)
    match plan.kind:
        case ConnectorKind.SDK:
            script = args[1:] if args and args[0] in _SCRIPT_FLAGS else args
            return _Reading(_SCRIPT_PHRASE, [], _SCRIPT_LABEL, " ".join(script))
        case ConnectorKind.REST:
            phrase, facts = _read_rest(args[0].upper(), args[1], args[2:])
            return _Reading(phrase, facts, _COMMAND_LABEL, " ".join(args))
        case ConnectorKind.CLI:
            phrase, facts = _read_cli(args)
            return _Reading(phrase, facts, _COMMAND_LABEL, " ".join(plan.argv))


def _read_rest(method: str, path: str, options: list[str]) -> tuple[str, list[ApprovalDetail]]:
    segments = [s for s in path.partition("?")[0].split("/") if s and not _VERSION_SEGMENT.match(s)]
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
            facts.extend(_fact(key, item))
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
    facts = [
        fact
        for key, value in parsed.items()
        if (text := _scalar_text(value))
        for fact in _fact(key, text)
    ]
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
            facts.extend(_fact(key, value))
        elif index + 1 < len(argv) and not argv[index + 1].startswith("-"):
            facts.extend(_fact(arg[2:], argv[index + 1]))
    return facts


def _fact(key: str, value: str) -> list[ApprovalDetail]:
    """Return the detail a key and value show, or none for an id the person deciding can't read."""
    if is_hidden_key(key):
        return []
    if key.lower() in _CONTENT_KEYS:
        return [ApprovalDetail(label=_CONTENT_LABEL, value=preview(value), expandable=True)]
    if len(value) > HIL_DESCRIPTION_VALUE_CHARS:
        return [ApprovalDetail(label=humanise_key(key), value=preview(value), expandable=True)]
    return [ApprovalDetail(label=humanise_key(key), value=value)]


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
