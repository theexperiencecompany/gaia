"""Guards on the OpenAPI document the TypeScript types are generated from.

Side-effect free, unlike scripts/export_openapi.py, which selects the
self-host deployment in os.environ before importing the app: importing that
module from a test would switch every later test in the process to self-host.
"""

from collections import Counter
from collections.abc import Iterator, Mapping
from typing import TypeVar, cast

# A generated name carries ``__`` only when pydantic built it from something
# other than the class name: a module path for two models sharing one name
# (``app__models__x__Name``), or the type arguments of a parameterised generic
# (``NotificationResponse_dict_str__Any__``). Both rename the TypeScript type
# when an unrelated model moves or a type argument changes, so the export
# refuses them: give the shape its own named model.
_MANGLED_MARKER = "__"
_REF_PREFIX = "#/components/schemas/"
_Schema = TypeVar("_Schema", bound=Mapping[str, object])
# What pydantic adds to a model used both as a request and a response.
_REQUEST_HALF = "-Input"
_RESPONSE_HALF = "-Output"


def _identifier(name: str) -> str:
    """Return the component name as a TypeScript/Python identifier.

    Pydantic suffixes a model used both as a request and a response with
    -Input/-Output; the dash is the only non-identifier character a
    component name carries, and dropping it keeps the name readable.
    """
    return name.replace("-", "")


def _with_renamed_refs(node: object, renames: Mapping[str, str]) -> object:
    """Return node with every reference renamed: a $ref, and a discriminator's mapping to one."""
    if isinstance(node, dict):
        return {key: _with_renamed_refs(value, renames) for key, value in node.items()}
    if isinstance(node, list):
        return [_with_renamed_refs(item, renames) for item in node]
    if isinstance(node, str) and node.startswith(_REF_PREFIX):
        name = node.removeprefix(_REF_PREFIX)
        return _REF_PREFIX + renames.get(name, name)
    return node


def _identical_pairs(schemas: Mapping[str, object]) -> dict[str, str]:
    """Return the -Input/-Output names whose two shapes are the same one, by the model's own name.

    Pydantic keeps a pair apart when only the names of the models inside it differ, so the pairs
    are merged from the inside out until none is left.
    """
    merged: dict[str, str] = {}
    while True:
        found = {
            half: name
            for half in schemas
            if half.endswith(_REQUEST_HALF) and half not in merged
            for name in [half.removesuffix(_REQUEST_HALF)]
            if name + _RESPONSE_HALF in schemas
            and _with_renamed_refs(schemas[half], merged)
            == _with_renamed_refs(schemas[name + _RESPONSE_HALF], merged)
        }
        if not found:
            return merged
        for half, name in found.items():
            merged |= {half: name, name + _RESPONSE_HALF: name}


def with_identifier_component_names(schema: _Schema) -> _Schema:
    """Rename every component schema (and every $ref to it) to an identifier."""
    schemas = cast("dict[str, dict[str, object]]", schema["components"])["schemas"]
    mangled = sorted(name for name in schemas if _MANGLED_MARKER in name)
    if mangled:
        raise SystemExit(
            "component names pydantic built from a module path (two models sharing a class"
            " name) or from a generic's type arguments; both drift when unrelated code moves."
            " Give each one its own named model:\n  " + "\n  ".join(mangled)
        )
    merged = _identical_pairs(schemas)
    renames = merged | {
        name: _identifier(name)
        for name in schemas
        if name not in merged and _identifier(name) != name
    }
    # Two renames can also land on one name (``A-Input`` and ``A-` + `Input``),
    # which would silently drop one component, so the count matters too.
    taken = Counter(new for name, new in renames.items() if name not in merged)
    clashes = sorted(
        {new for new in renames.values() if new in schemas}
        | {new for new in taken if taken[new] > 1 or new in merged.values()}
    )
    if clashes:
        raise SystemExit(
            "the Input/Output rename collides with another component; rename one of the"
            f" models so both keep a name of their own: {clashes}"
        )
    if not renames:
        return schema

    renamed = _with_renamed_refs(schema, renames)
    assert isinstance(renamed, dict)
    document = cast("dict[str, object]", renamed)
    components = cast("dict[str, dict[str, object]]", document["components"])
    components["schemas"] = {
        renames.get(name, name): body for name, body in components["schemas"].items()
    }
    return cast("_Schema", document)


def _iter_refs(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            yield ref
        union = node.get("discriminator")
        mapping = union.get("mapping") if isinstance(union, dict) else None
        if isinstance(mapping, dict):
            yield from map(str, mapping.values())
        for value in node.values():
            yield from _iter_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_refs(item)


def assert_refs_resolve(schema: Mapping[str, object]) -> None:
    """Every ``$ref`` in the document names a component that exists.

    A hand-written ref (``ERROR_RESPONSES``' envelope) keeps pointing at a name
    pydantic is free to rename — a model that becomes both a request and a
    response body exports as ``NameInput``/``NameOutput`` — and the generated
    TypeScript then silently types that body as ``unknown``.
    """
    components = cast("dict[str, dict[str, object]]", schema.get("components", {}))
    schemas = components.get("schemas", {})
    dangling = sorted(
        {
            ref
            for ref in _iter_refs(schema)
            if not ref.startswith(_REF_PREFIX) or ref[len(_REF_PREFIX) :] not in schemas
        }
    )
    if dangling:
        raise SystemExit(
            "the document references components that do not exist; a hand-written $ref"
            " outlived the model it names:\n  " + "\n  ".join(dangling)
        )
