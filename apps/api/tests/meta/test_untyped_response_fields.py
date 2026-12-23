"""No response field may generate unknown in the TypeScript.

The route-level check only sees the outermost annotation, so a typed response
model could still hand every consumer a dict[str, Any] field to cast. This walks
the whole tree. A field that really holds any JSON says so with JsonValue
(app/models/field_types.py), which exports under its own name.
"""

from fastapi.routing import APIRoute, RouteContext

from tests.helpers import present
from tests.meta.response_types import walk_response


def _label(ctx: RouteContext) -> str:
    route = ctx.original_route
    assert isinstance(route, APIRoute)
    return f"{','.join(sorted(present(route.methods)))} {ctx.path} ({route.name})"


def test_no_response_field_is_untyped(routes: list[RouteContext]) -> None:
    found: set[str] = set()
    for ctx in routes:
        route = ctx.original_route
        assert isinstance(route, APIRoute)
        if route.response_model is not None:
            found |= walk_response(route.response_model, _label(ctx)).untyped
    assert sorted(found) == [], (
        "response fields that generate `unknown` for every TypeScript consumer: give each a "
        "real type (a model, an enum, dict[str, <type>], WireJson)"
    )
