"""Write the API's OpenAPI document to apps/api/openapi.json.

The generated TypeScript types (libs/shared/ts/src/api/generated) are built
from this file, and CI fails when it drifts from the routes. Run through
mise api:types, which regenerates both.

Usage (from apps/api)::

    uv run python scripts/export_openapi.py
"""

import json
import os
from pathlib import Path
import sys
from typing import cast

API_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API_ROOT))
# create_app() mounts app/static relative to the working directory.
os.chdir(API_ROOT)

import tests.offline_env  # noqa: F401 -- must run before any app import

# The document covers the whole API surface across deployment modes: under the
# offline default (ENV=development, AUTH_MODE=workos) the self-host routers
# (/setup, /auth) are unmounted and their shapes would be missing from the
# generated contract. Self-host mode mounts a strict superset — nothing
# workos-only unmounts — so exporting under it keeps every existing path
# byte-identical while adding the setup shapes.
os.environ["ENV"] = "selfhost"
os.environ["AUTH_MODE"] = "local"

from app.core.app_factory import create_app
from app.models.push_schema import with_push_schema
from app.models.tool_card_schema import with_tool_card_schemas
from scripts.openapi_contract import assert_refs_resolve, with_identifier_component_names

OUTPUT = API_ROOT / "openapi.json"


def _operation_count(paths: object) -> int:
    return sum(len(methods) for methods in cast("dict[str, dict[str, object]]", paths).values())


def main() -> None:
    schema = with_identifier_component_names(
        with_push_schema(with_tool_card_schemas(create_app().openapi()))
    )
    assert_refs_resolve(schema)
    OUTPUT.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
    operations = _operation_count(schema["paths"])
    print(f"wrote {OUTPUT.relative_to(API_ROOT.parent.parent)}: {operations} operations")


if __name__ == "__main__":
    main()
