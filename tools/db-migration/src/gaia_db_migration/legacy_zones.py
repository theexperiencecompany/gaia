"""Convert the timezone spellings an old client stored to the ones ValidTimezone takes.

decisions.yaml's legacy_timezones holds the founder's table: a colon-less offset becomes the
same ±HH:MM offset, a listed abbreviation becomes its zone. Every field a stored model types
ValidTimezone goes through canonical_zone, so the transfer, verify and export-back agree.
"""

from collections.abc import Mapping, Sequence
import functools
import re
from typing import cast

import yaml

from app.utils.timezone import Timezone
from gaia_db_migration.paths import ARRAY_MARKER, MAP_KEY
from gaia_db_migration.plan import DECISIONS_PATH
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import Normaliser, Quarantined

#: An offset without a colon (+04, +0330) or with zero seconds (-07:00:00).
LEGACY_OFFSET = re.compile(
    r"(?P<sign>[+-])(?P<hours>\d{2})(?:(?P<minutes>\d{2})|:(?P<colon_minutes>\d{2}):00)?"
)
#: A path's steps: a key, MAP_KEY for any key, or ARRAY_MARKER for each element.
PATH_STEP = re.compile(rf"{re.escape(ARRAY_MARKER)}|[^.\[\]]+")


@functools.cache
def abbreviations() -> dict[str, str]:
    """Return decisions.yaml's abbreviation table, refusing an entry that names no zone."""
    table = yaml.safe_load(DECISIONS_PATH.read_text())["legacy_timezones"]
    unknown = sorted(name for name, zone in table.items() if Timezone.try_parse(zone) is None)
    if unknown:
        raise ValueError(f"decisions.yaml legacy_timezones maps {unknown} to no known zone")
    return {str(name): str(zone) for name, zone in table.items()}


def canonical_zone(value: str, path: str) -> str:
    """Return value as ValidTimezone stores it; a value no rule converts quarantines, naming it.

    The reason carries the value, unlike other quarantines: a zone spelling is not personal data.
    """
    offset = LEGACY_OFFSET.fullmatch(value)
    if offset is not None:
        value = f"{offset['sign']}{offset['hours']}:{offset['minutes'] or offset['colon_minutes'] or '00'}"
    zone = Timezone.try_parse(abbreviations().get(value, value))
    if zone is None:
        raise Quarantined(f"{path}: timezone {value!r} is in no legacy_timezones rule")
    canonical: str = zone.value
    return canonical


def legacy_zones(paths: frozenset[str]) -> Normaliser:
    """Return the rewrite converting the zone at each of paths (a model's ValidTimezone fields)."""
    steps = [PATH_STEP.findall(path) for path in sorted(paths)]

    def rewrite(document: RawDocument) -> RawDocument:
        for path in steps:
            converted = _convert_at(document, path, "")
            if not isinstance(converted, dict):
                raise TypeError("a document converted to something other than a document")
            document = cast("RawDocument", converted)
        return document

    rewrite.__name__ = f"legacy_zones({', '.join(sorted(paths))})"
    return rewrite


def _convert_at(node: object, steps: Sequence[str], where: str) -> object:
    if not steps:
        return canonical_zone(node, where) if isinstance(node, str) else node
    step, rest = steps[0], steps[1:]
    if step == ARRAY_MARKER:
        if not isinstance(node, list):
            return node
        return [_convert_at(child, rest, f"{where}{ARRAY_MARKER}") for child in node]
    if not isinstance(node, Mapping):
        return node
    mapping = cast("Mapping[str, object]", node)
    keys = list(mapping) if step == MAP_KEY else [step] if step in mapping else []
    if not keys:
        return node
    return {
        **mapping,
        **{
            key: _convert_at(mapping[key], rest, f"{where}.{key}" if where else key) for key in keys
        },
    }
