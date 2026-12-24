"""Write the whole Postgres schema as one readable map, with what the data in it shows.

One block per table: each column's type, nullability, default and foreign key, then the table's
CHECKs and indexes, and beside each column what pg_stats says about the rows (after ANALYZE).
The point is reading the schema in one pass, so these classes of mistake stand out:

  ALWAYS-NULL     no row ever set it: a dead column, or a feature nobody has used
  ONE-VALUE       every row holds the same value: a constant, or a flag nothing changes
  DEFAULT-UNSEEN  the default never appears in the data: the default contradicts how rows are written

Values are printed only for columns that cannot hold personal text (booleans, numbers, and text
a CHECK closes to a set), so the map is safe to read from a copy of production data.
Run it on a rehearsal copy or a local database, never on production.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
from typing import cast

import psycopg
from psycopg.rows import DictRow, dict_row

ALWAYS_NULL_SHARE = 0.999
#: The most-common values cover the column when their frequencies sum to this.
FULL_COVERAGE = 0.999
SHOWN_VALUES = 6
SAFE_TYPES = ("boolean", "integer", "bigint", "smallint", "numeric", "double precision", "real")
#: pg_stats spells booleans as t and f.
PG_BOOLEANS = {"true": "t", "false": "f"}
ON_TABLE = re.compile(r" ON public\.\S+")
DEFAULT_LITERAL = re.compile(
    r"^'(?P<value>[^']*)'(::[\w ]+)?$|^(?P<bare>true|false|-?\d+(\.\d+)?)$"
)

TABLES = """
SELECT c.oid, c.relname AS table, c.reltuples::bigint AS rows, obj_description(c.oid) AS comment
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname <> 'alembic_version'
ORDER BY c.relname
"""
COLUMNS = """
SELECT a.attrelid AS oid, a.attname AS column, format_type(a.atttypid, a.atttypmod) AS type,
       a.attnotnull AS not_null, a.attgenerated = 's' AS generated,
       pg_get_expr(d.adbin, d.adrelid) AS default,
       (SELECT string_agg(cf.relname || '(' || con.confdeltype::text || ')', ',')
          FROM pg_constraint con JOIN pg_class cf ON cf.oid = con.confrelid
         WHERE con.conrelid = a.attrelid AND con.contype = 'f' AND con.conkey[1] = a.attnum
       ) AS references
FROM pg_attribute a
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE a.attnum > 0 AND NOT a.attisdropped
  AND a.attrelid IN (SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = 'public')
ORDER BY a.attrelid, a.attnum
"""
CONSTRAINTS = """
SELECT con.conrelid AS oid, con.contype AS kind, pg_get_constraintdef(con.oid) AS definition
FROM pg_constraint con JOIN pg_namespace n ON n.oid = con.connamespace
WHERE n.nspname = 'public' AND con.contype = 'c'
UNION ALL
SELECT i.indrelid, 'i', pg_get_indexdef(i.indexrelid)
FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
"""
STATS = """
SELECT tablename AS table, attname AS column, null_frac, n_distinct,
       most_common_vals::text AS values, most_common_freqs AS freqs
FROM pg_stats WHERE schemaname = 'public'
"""


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    not_null: bool
    generated: bool
    default: str | None
    references: str | None


@dataclass(frozen=True)
class Stats:
    null_share: float
    distinct: float
    values: list[str]
    freqs: list[float]


def _values(text: str | None) -> list[str]:
    """Split pg_stats' anyarray text ({a,"b c",NULL}) into its elements."""
    if not text:
        return []
    return [v.strip('"') for v in re.findall(r'"(?:[^"\\]|\\.)*"|[^,{}]+', text)]


def _default_literal(default: str | None) -> str | None:
    match = DEFAULT_LITERAL.match(default or "")
    if match is None:
        return None
    if match.group("value") is not None:
        return cast("str", match.group("value"))
    bare = match.group("bare")
    return PG_BOOLEANS.get(bare, bare)


def _closed_set(column: str, checks: list[str]) -> bool:
    """Whether a CHECK names the column against a fixed list, so its text values are an enum."""
    return any(re.search(rf"\b{re.escape(column)}\b.*(= ANY|IN \()", check) for check in checks)


def _tags(column: Column, stats: Stats | None, rows: int, checks: list[str]) -> str:
    if stats is None or rows == 0:
        return ""
    if stats.null_share >= ALWAYS_NULL_SHARE:
        return "  [ALWAYS-NULL]"
    shown = column.type in SAFE_TYPES or _closed_set(column.name, checks)
    tags: list[str] = []
    if stats.distinct == 1 and stats.null_share == 0:
        tags.append("ONE-VALUE" + (f" {stats.values[0]}" if shown and stats.values else ""))
    else:
        if stats.null_share > 0:
            tags.append(f"null {stats.null_share:.0%}")
        distinct = stats.distinct if stats.distinct >= 0 else -stats.distinct * rows
        tags.append(f"d={distinct:.0f}")
        if shown and stats.values:
            tags.append("{" + ",".join(stats.values[:SHOWN_VALUES]) + "}")
    literal = _default_literal(column.default)
    covered = sum(stats.freqs) >= FULL_COVERAGE * (1 - stats.null_share)
    if literal is not None and stats.values and covered and literal not in stats.values:
        tags.append("DEFAULT-UNSEEN")
    return "  [" + " ".join(tags) + "]"


def render(dsn: str) -> str:
    """Analyze the database at dsn and return its map."""
    with psycopg.Connection[DictRow].connect(
        dsn, autocommit=True, row_factory=dict_row
    ) as connection:
        connection.execute("ANALYZE")
        tables = connection.execute(TABLES).fetchall()
        columns: dict[int, list[Column]] = {}
        for row in connection.execute(COLUMNS):
            columns.setdefault(row.pop("oid"), []).append(
                Column(
                    row["column"],
                    row["type"],
                    row["not_null"],
                    row["generated"],
                    row["default"],
                    row["references"],
                )
            )
        checks: dict[int, list[str]] = {}
        indexes: dict[int, list[str]] = {}
        for row in connection.execute(CONSTRAINTS):
            (checks if row["kind"] == "c" else indexes).setdefault(row["oid"], []).append(
                row["definition"]
            )
        stats = {
            (row["table"], row["column"]): Stats(
                row["null_frac"],
                row["n_distinct"],
                _values(row["values"]),
                list(row["freqs"] or []),
            )
            for row in connection.execute(STATS)
        }
    blocks: list[str] = []
    for table in tables:
        oid, name, rows = table["oid"], table["table"], max(table["rows"], 0)
        table_checks = checks.get(oid, [])
        lines = [
            f"## {name} ({rows} rows)" + (f" -- {table['comment']}" if table["comment"] else "")
        ]
        for column in columns.get(oid, []):
            flags = " NN" if column.not_null else ""
            if column.generated:
                flags += " GEN"
            elif column.default:
                flags += f" ={column.default}"
            flags += f" FK>{column.references}" if column.references else ""
            tags = _tags(column, stats.get((name, column.name)), rows, table_checks)
            lines.append(f"{column.name} {column.type}{flags}{tags}")
        lines += [f"CHECK {check}" for check in table_checks]
        lines += [f"IDX {ON_TABLE.sub('', index)}" for index in indexes.get(oid, [])]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dsn", required=True, help="the database to map; never production")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # a local dev script, run by the operator on their own arguments
    args.out.write_text(render(args.dsn))  # NOSONAR
    print(f"schema map written to {args.out}")


if __name__ == "__main__":
    main()
