"""Parse a stored document through its model and prove the parse lost or changed nothing.

Pydantic in lax mode coerces ("2025-01-01" becomes a datetime) and an extra="ignore" model drops
what it has no field for. Either would move data silently, so the parse is compared with the
document it came from, leaf by leaf: a stored value the model dropped, or one it turned into a
different value, is a finding. Only a null or empty unmodelled value carries no data and passes.
The fix for a finding is a named normalisation (normalise.py) or a declared drop, never a looser
comparison.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import Enum
from fnmatch import fnmatchcase
from typing import TypeVar, cast

from bson import ObjectId
from pydantic import BaseModel, ValidationError

from gaia_db_migration.paths import ARRAY_MARKER

TModel = TypeVar("TModel", bound=BaseModel)


@dataclass(frozen=True)
class Finding:
    """Why a document did not parse faithfully: a path and a reason, never the value."""

    path: str
    reason: str


class UnfaithfulParseError(ValueError):
    """The model refused the document, or accepted it only by dropping or changing a value."""

    def __init__(self, findings: list[Finding]) -> None:
        super().__init__("; ".join(f"{f.path}: {f.reason}" for f in findings))
        self.findings = findings


def parse(
    model: type[TModel], document: Mapping[str, object], dropped: frozenset[str] = frozenset()
) -> TModel:
    """Validate document with model, raising unless every stored value survives unchanged.

    dropped holds glob patterns over field paths the transfer decided not to keep.
    """
    try:
        parsed = model.model_validate(document)
    except ValidationError as error:
        raise UnfaithfulParseError(
            [
                Finding(".".join(str(part) for part in issue["loc"]), issue["type"])
                for issue in error.errors()
            ]
        ) from None
    kept = as_stored(parsed, either_name=True)
    findings = [
        finding
        for finding in _compare(document, kept, "")
        if not any(fnmatchcase(finding.path, pattern) for pattern in dropped)
    ]
    if findings:
        raise UnfaithfulParseError(findings)
    return parsed


def as_stored(value: object, *, either_name: bool = False) -> object:
    """Return a parsed value as plain data keyed by stored name, bypassing custom serializers.

    either_name keys an aliased field under its name too: a model that populates by name reads
    a document stored under either, so the parse check must find the value under both.
    """
    if isinstance(value, BaseModel):
        tree: dict[str, object] = {}
        for name, field in type(value).model_fields.items():
            child = as_stored(getattr(value, name), either_name=either_name)
            tree[field.alias or name] = child
            if either_name:
                tree[name] = child
        # A field the model now derives is compared with the value stored for it.
        for name in type(value).model_computed_fields:
            tree[name] = as_stored(getattr(value, name), either_name=either_name)
        tree.update(
            {
                key: as_stored(child, either_name=either_name)
                for key, child in (value.model_extra or {}).items()
            }
        )
        return tree
    if isinstance(value, Mapping):
        return {key: as_stored(child, either_name=either_name) for key, child in value.items()}
    if isinstance(value, list | tuple):
        return [as_stored(child, either_name=either_name) for child in value]
    return value


def canonical(value: object) -> object:
    """Return value in the one form both sides of a comparison are reduced to."""
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        # Mongo keeps milliseconds: a Postgres instant written back to it loses the rest.
        return aware.astimezone(UTC).replace(microsecond=value.microsecond // 1000 * 1000)
    if isinstance(value, date):
        # Mongo has no date type: a calendar day is stored as its ISO text.
        return value.isoformat()
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, Mapping):
        return {str(key): canonical(child) for key, child in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        children = [canonical(child) for child in value]
        return sorted(children, key=repr) if isinstance(value, set | frozenset) else children
    return value


def carries_data(value: object) -> bool:
    """Whether dropping value would lose information: null and empty containers carry none."""
    if value is None:
        return False
    if isinstance(value, Mapping | list | tuple | set | frozenset):
        return len(value) > 0
    return True


def _compare_as_set(
    stored: list[object], kept: set[object] | frozenset[object], path: str
) -> Iterator[Finding]:
    """Compare a stored list with the set a model kept: order is meaningless, a collapsed duplicate is not."""
    if len(stored) != len(kept):
        yield Finding(path, "duplicates dropped by the model")
    elif canonical(set(stored)) != canonical(kept):
        yield Finding(path, "value changed by the model")


def _compare(stored: object, kept: object, path: str) -> Iterator[Finding]:
    if isinstance(stored, Mapping) and isinstance(kept, Mapping):
        kept_map = cast("Mapping[object, object]", kept)
        for key, child in cast("Mapping[object, object]", stored).items():
            child_path = f"{path}.{key}" if path else str(key)
            if key not in kept_map:
                if carries_data(child):
                    yield Finding(child_path, "dropped by the model")
                continue
            yield from _compare(child, kept_map[key], child_path)
        return
    if isinstance(stored, list) and isinstance(kept, set | frozenset):
        yield from _compare_as_set(
            cast("list[object]", stored), cast("set[object] | frozenset[object]", kept), path
        )
        return
    if isinstance(stored, list) and isinstance(kept, list | tuple):
        if len(stored) != len(kept):
            yield Finding(path, "array length changed by the model")
            return
        for stored_child, kept_child in zip(stored, kept, strict=True):
            yield from _compare(stored_child, kept_child, f"{path}{ARRAY_MARKER}")
        return
    if canonical(stored) != canonical(kept):
        yield Finding(path, "value changed by the model")
