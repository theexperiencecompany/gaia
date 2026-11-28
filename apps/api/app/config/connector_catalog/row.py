"""One catalog connector as data: its id, its name, and its connector spec, whose capability line is also its description."""

from typing import Any, NamedTuple


class CatalogRow(NamedTuple):
    id: str
    name: str
    # A ConnectorSpec as plain data; the catalog validates it at import.
    spec: dict[str, Any]
