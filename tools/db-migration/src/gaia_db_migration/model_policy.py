"""Derive, from each collection's document model, which stored strings may keep their value.

A string keeps its value only where the model says it is structural: a member of an enum or
Literal, a pattern-constrained string, a ValidTimezone, or a non-string type (a timestamp or
number stored as a string).
Identifier fields keep only values in an opaque-token format. Every other string, and every
string in a collection with no model, is overwritten.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
import importlib
import pkgutil
import types
from typing import Annotated, Literal, Protocol, TypeAlias, Union, get_args, get_origin

from pydantic import BaseModel, EmailStr

from app.db import repositories
from app.db.repositories.postgres_base import _PostgresBase
from app.utils.timezone import ValidTimezone
from gaia_db_migration.paths import ARRAY_MARKER, MAP_KEY
from gaia_db_migration.stored_models import (
    ENTRY_VARIANTS,
    StoredConversationHead,
    StoredEntryEnvelope,
)

#: Field names whose string values are opaque identifiers, never personal data.
IDENTIFIER_FIELDS = frozenset({"_id", "id"})
IDENTIFIER_SUFFIXES = ("_id", "_ids")
#: Stored identifier keys every repository writes without declaring them on the model.
ALWAYS_KEPT_PATHS = frozenset({"_id"})
#: Collections whose _id is a name the code defines (a release step), not a generated id: kept
#: as it is, after the PII guard checks it, so the snapshot names the steps the release reads.
CODE_NAMED_IDS = frozenset({"deploy_steps"})
#: The validator a ValidTimezone carries, holding its string to an IANA name or an offset.
ZONE_VALIDATOR = get_args(ValidTimezone)[1]


class StringRule(Enum):
    #: Structural by type: kept, after the PII guard checks it.
    KEEP = "keep"
    #: Kept only when the value is an opaque token; otherwise a same-length fake token.
    IDENTIFIER = "identifier"
    FAKE_EMAIL = "fake_email"


#: A closed, code-defined value set (an enum's or Literal's members): kept only if a member.
Members: TypeAlias = frozenset[str]
Rule: TypeAlias = StringRule | Members


class CollectionPolicy(Protocol):
    def rule(self, path: str) -> Rule | None: ...

    def declares(self, path: str) -> bool:
        """Whether a model declares a field at path, which makes its key schema, never personal data."""
        ...


@dataclass(frozen=True)
class ModelPolicy:
    """Rules read off a document model, by stored path, and every path it declares a field at.

    A path segment MAP_KEY stands for any key of a dict field, so a map's values follow its value type.
    """

    rules: dict[str, Rule]
    declared: frozenset[str]

    def rule(self, path: str) -> Rule | None:
        exact = self.rules.get(path)
        if exact is not None:
            return exact
        segments = path.split(".")
        return next(
            (
                rule
                for pattern, rule in self.rules.items()
                if MAP_KEY in pattern and _matches(pattern.split("."), segments)
            ),
            None,
        )

    def declares(self, path: str) -> bool:
        return path in self.declared


@dataclass(frozen=True)
class IdentifierPolicy:
    """For a collection with no model: identifier and reference fields, and closed sets, keep strings."""

    references: frozenset[str] = frozenset()
    closed: Mapping[str, Members] = field(default_factory=dict)

    def rule(self, path: str) -> Rule | None:
        last = path.rsplit(".", 1)[-1].removesuffix(ARRAY_MARKER)
        if is_identifier(last) or path in self.references:
            return StringRule.IDENTIFIER
        return self.closed.get(path)

    def declares(self, path: str) -> bool:
        return path in ALWAYS_KEPT_PATHS


@dataclass
class _Walk:
    """What a walk over a collection's models collects, and the models it is inside."""

    rules: dict[str, Rule]
    declared: set[str] = field(default_factory=set)
    visiting: set[type] = field(default_factory=set)
    #: The paths a ValidTimezone holds.
    zones: set[str] = field(default_factory=set)


def _matches(pattern: list[str], segments: list[str]) -> bool:
    """Whether a stored path's segments fit a rule's, where a MAP_KEY segment takes any key."""
    return len(pattern) == len(segments) and all(
        expected == actual
        or (expected.startswith(MAP_KEY) and actual.endswith(expected.removeprefix(MAP_KEY)))
        for expected, actual in zip(pattern, segments, strict=True)
    )


def is_identifier(field_name: str) -> bool:
    return field_name in IDENTIFIER_FIELDS or field_name.endswith(IDENTIFIER_SUFFIXES)


#: Models the conversation log stores beside the repository's document model. An entry is its
#: envelope plus one Entry variant, so every variant's rules apply: kind keeps the union of the
#: variants' kind Literals, and each variant's own enums keep their members.
STORED_MODELS: dict[str, tuple[type[BaseModel], ...]] = {
    "conversations": (StoredConversationHead,),
    "conversation_entries": (StoredEntryEnvelope, *ENTRY_VARIANTS),
}


def collection_models() -> dict[str, tuple[type[BaseModel], ...]]:
    """Map each collection to every model its documents are stored and read with."""
    for module in pkgutil.iter_modules(repositories.__path__):
        importlib.import_module(f"{repositories.__name__}.{module.name}")
    models: dict[str, type[BaseModel]] = {}
    for repository in _subclasses(_PostgresBase):
        table = getattr(repository, "table", None)
        name = getattr(table, "__tablename__", None)
        model = getattr(repository, "document_model", None)
        if isinstance(name, str) and isinstance(model, type) and issubclass(model, BaseModel):
            if models.setdefault(name, model) is not model:
                raise ValueError(f"{name} has two document models: {models[name]} and {model}")
    stored: dict[str, tuple[type[BaseModel], ...]] = {
        name: (model,) for name, model in models.items()
    }
    for name, extra in STORED_MODELS.items():
        stored[name] = (*stored.get(name, ()), *extra)
    return stored


def _subclasses(cls: type) -> Iterator[type]:
    for subclass in cls.__subclasses__():
        yield subclass
        yield from _subclasses(subclass)


def policy_for(
    models: tuple[type[BaseModel], ...],
    *,
    code_named_id: bool = False,
    references: frozenset[str] = frozenset(),
    closed: Mapping[str, Members] = types.MappingProxyType({}),
) -> CollectionPolicy:
    """Return the collection's string rules: from all its models, or identifiers only without one.

    references are the paths the transfer resolves against another table, whatever their name
    (created_by): their ids keep, so the snapshot's links resolve as prod's do. closed are the
    paths a table CHECK closes to a value set (a str-typed trigger_type): a member keeps.
    """
    if not models:
        return IdentifierPolicy(references, closed)
    id_rule = StringRule.KEEP if code_named_id else StringRule.IDENTIFIER
    walk = _Walk(rules=dict.fromkeys(ALWAYS_KEPT_PATHS, id_rule))
    for model in models:
        _collect_model(model, "", walk)
    for path, members in closed.items():
        _add_members(walk.rules, path, members)
    walk.rules.update(dict.fromkeys(references, StringRule.IDENTIFIER))
    return ModelPolicy(walk.rules, frozenset(walk.declared))


def _kept_by_shape(metadata: Sequence[object], path: str, walk: _Walk) -> bool:
    """Keep path when its constraints hold its string to a fixed shape: a pattern, or a zone."""
    zone = ZONE_VALIDATOR in metadata
    if not zone and not any(getattr(constraint, "pattern", None) for constraint in metadata):
        return False
    walk.rules[path] = StringRule.KEEP
    if zone:
        walk.zones.add(path)
    return True


def zone_paths(*models: type[BaseModel]) -> frozenset[str]:
    """Return every stored path at which one of models holds a ValidTimezone."""
    walk = _Walk(rules={})
    for model in models:
        _collect_model(model, "", walk)
    return frozenset(walk.zones)


def _collect_model(model: type[BaseModel], prefix: str, walk: _Walk) -> None:
    if model in walk.visiting:
        return
    walk.visiting.add(model)
    for name, info in model.model_fields.items():
        stored = info.alias or name
        path = f"{prefix}{stored}"
        walk.declared.add(path)
        if not _kept_by_shape(info.metadata, path, walk):
            _collect(info.annotation, path, stored, walk)
    # A document stores what a computed field derives (an account's status); its value is the
    # model's to check, so it keeps the same rules a declared field of its type would.
    for name, computed in model.model_computed_fields.items():
        stored = computed.alias or name
        path = f"{prefix}{stored}"
        walk.declared.add(path)
        _collect(computed.return_type, path, stored, walk)
    walk.visiting.discard(model)


def _collect(annotation: object, path: str, name: str, walk: _Walk) -> None:
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is Annotated:
        if not _kept_by_shape(args[1:], path, walk):
            _collect(args[0], path, name, walk)
    elif origin in (Union, types.UnionType):
        for arg in args:
            _collect(arg, path, name, walk)
    elif origin in (list, set, frozenset, tuple):
        for arg in args:
            if arg is not Ellipsis:
                _collect(arg, f"{path}{ARRAY_MARKER}", name, walk)
    elif origin is dict:
        _collect(args[1], f"{path}.{MAP_KEY}", name, walk)
    elif origin is Literal:
        _add_members(walk.rules, path, frozenset(str(arg) for arg in args))
    elif origin is None:
        _collect_leaf(annotation, path, name, walk)


def _collect_leaf(annotation: object, path: str, name: str, walk: _Walk) -> None:
    if annotation is EmailStr:
        walk.rules[path] = StringRule.FAKE_EMAIL
    elif annotation is str:
        if is_identifier(name):
            walk.rules[path] = StringRule.IDENTIFIER
    elif not isinstance(annotation, type) or annotation in (object, type(None)):
        return
    elif issubclass(annotation, Enum):
        _add_members(walk.rules, path, frozenset(str(member.value) for member in annotation))
    elif issubclass(annotation, BaseModel):
        _collect_model(annotation, f"{path}.", walk)
    else:
        walk.rules[path] = StringRule.KEEP


def _add_members(policy: dict[str, Rule], path: str, members: Members) -> None:
    """Union members a path collects from several models; a broader rule already there wins."""
    existing = policy.get(path)
    if existing is None:
        policy[path] = members
    elif isinstance(existing, frozenset):
        policy[path] = existing | members
