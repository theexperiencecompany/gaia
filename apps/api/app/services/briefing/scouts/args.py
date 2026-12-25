"""The placeholders a scout's calls carry: the user's own account on the app, and moving times.

A recipe holds $account.<key> (the account's handle, username, user id or email, as its
identity names them) and the brief's times ($since, $now, $in_7_days, each also as _date,
_unix and _ms), never their values, so one recipe reads every user's own account on every
day. They are filled here, before the playbook runner sees the steps; a lookup's
$each.<field> becomes the runner's own $item.<field>.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
import re

from app.constants.scouts import SCOUT_AHEAD, SCOUT_SINCE
from app.services.workflow.playbook.evaluator import PlaceholderError

#: $account.handle, $account.user_id: the user's own identity on the app.
_ACCOUNT = re.compile(r"\$account\.(?P<key>[A-Za-z_]\w*)", re.ASCII)
#: $since, $now_unix, $in_7_days_date: a moment relative to the brief, in one layout.
_MOMENT = re.compile(
    r"\$(?P<root>since|now|in_7_days)_(?P<layout>date|unix|ms)\b|\$(?P<bare>since|in_7_days)\b"
)
_EACH = re.compile(r"\$each\.")
#: An account's username is its handle wherever the app's identity names no handle of its own.
_ALIASES: Mapping[str, tuple[str, ...]] = {
    "handle": ("handle", "username", "login"),
    "id": ("id", "user_id"),
}
_MS = 1000
_NUMERIC = frozenset({"unix", "ms"})


@dataclass(frozen=True, slots=True)
class CallContext:
    """What a scout's placeholders fill from: the user's account on the app, and the brief's now."""

    account: Mapping[str, str]
    now: datetime


def account_values(account: Mapping[str, str]) -> dict[str, str]:
    """Return every $account key the account answers, its aliases (handle, id) included."""
    values = {key: value for key, value in account.items() if value}
    for alias, keys in _ALIASES.items():
        found = next((values[k] for k in keys if k in values), None)
        if found is not None:
            values.setdefault(alias, found)
    return values


def _moment(root: str, now: datetime) -> datetime:
    if root == "since":
        return now - SCOUT_SINCE
    if root == "in_7_days":
        return now + SCOUT_AHEAD
    return now


def _layout(moment: datetime, layout: str | None) -> str:
    if layout == "date":
        return moment.date().isoformat()
    if layout == "unix":
        return str(int(moment.timestamp()))
    if layout == "ms":
        return str(int(moment.timestamp() * _MS))
    return moment.isoformat(timespec="seconds")


def _filled(text: str, context: CallContext) -> str | int:
    values = account_values(context.account)

    def account(match: re.Match[str]) -> str:
        key = match.group("key")
        if key not in values:
            raise PlaceholderError(
                message=f"$account.{key} is not part of this account",
                why=f"the account's identity holds {', '.join(sorted(values)) or 'nothing'}",
                fix="relearn the scout for this account",
            )
        return values[key]

    def moment(match: re.Match[str]) -> str:
        root = match.group("root") or match.group("bare")
        return _layout(_moment(root, context.now), match.group("layout"))

    filled = _MOMENT.sub(moment, _ACCOUNT.sub(account, text))
    whole = _MOMENT.fullmatch(text)
    # A whole unix or ms placeholder is a number to the tool, not text.
    return int(filled) if whole is not None and whole.group("layout") in _NUMERIC else filled


def _walk(value: object, leaf: Callable[[str], object]) -> object:
    if isinstance(value, str):
        return leaf(value)
    if isinstance(value, Mapping):
        return {key: _walk(item, leaf) for key, item in value.items()}
    if isinstance(value, list):
        return [_walk(item, leaf) for item in value]
    return value


def fill_args(args: Mapping[str, object], context: CallContext) -> dict[str, object]:
    """Fill a call's $account and moment placeholders; raise when the account lacks a key it names."""
    return {key: _walk(value, lambda text: _filled(text, context)) for key, value in args.items()}


def each_as_item(args: Mapping[str, object]) -> dict[str, object]:
    """Write a fanned-out call's $each.<field> as the runner's $item.<field>."""
    return {
        key: _walk(value, lambda text: _EACH.sub("$item.", text)) for key, value in args.items()
    }
