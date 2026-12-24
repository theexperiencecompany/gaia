"""Profile what a non-production Postgres's rows show and diff it against the declared schema.

Run through mise db:profile, which starts it in a Linux container (Desbordante ships Linux
wheels for x86_64 only). Per table it reports what the data says the schema should declare:

  NEVER-NULL       a nullable column no row leaves null: a missing NOT NULL
  CLOSED-SET       text with a handful of values and no CHECK: a missing one_of
  ONE-VALUE        every row holds one value: a constant, or a flag nothing changes
  ALWAYS-NULL      no row sets it: a dead column
  NEVER-EMPTY      text no row leaves blank, with no CHECK and no FK to hold it
  DEPENDS          A determines B in every row (Desbordante HyFD, then checked on the full
                   table): B restates state A already holds
  NO-FK            every value of a child id column exists in a parent key, with no FK

Before the profile it plants one redundancy and one missing FK in a scratch database on the
same server and fails unless both are found, so a run that reports nothing proves something.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import sys
from urllib.parse import urlsplit, urlunsplit

import desbordante  # ty: ignore[import-not-found]  # installed only for this run, through uv run --with
import pandas as pd
import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5432/gaia_transfer"
#: Hosts that are this machine; anything else could be production, so the profile refuses it.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})
CONTAINER_HOST = "host.docker.internal"
CONTROL_DATABASE = "gaia_profile_control"

#: A finding on fewer rows than this is noise: three rows agreeing proves nothing.
MIN_ROWS = 20
CLOSED_SET_MAX_VALUES = 12
CLOSED_SET_MIN_ROWS = 50
#: Rows per table Desbordante mines for dependencies; each candidate is then checked on every row.
FD_SAMPLE_ROWS = 20_000
#: A determinant must repeat: one that is nearly unique determines everything and says nothing.
FD_MAX_DISTINCT_SHARE = 0.5
#: Text past this many values is prose (a title, a prompt), which pins other columns by accident.
FD_MAX_TEXT_VALUES = 100
#: A child column with fewer distinct values is included in too many keys by chance.
IND_MIN_DISTINCT = 3
SHOWN_VALUE_CHARS = 40
#: Stands in for null, so a null is one value of its own when grouping; Postgres text cannot hold NUL.
NULL_MARK = "<<null>>"

TEXT_TYPES = frozenset({"text", "character varying", "character"})
#: Types whose values compare for equality, so distinct counts and dependencies mean something.
COMPARABLE_TYPES = TEXT_TYPES | frozenset(
    {
        "boolean",
        "integer",
        "bigint",
        "smallint",
        "numeric",
        "uuid",
        "date",
        "timestamp with time zone",
        "timestamp without time zone",
    }
)
#: A clock value matching another column is coincidence of when rows were written, not state.
TIME_TYPES = frozenset({"date", "timestamp with time zone", "timestamp without time zone"})
KEY_TYPES = TEXT_TYPES | frozenset({"uuid"})

TABLES = """
SELECT c.oid, c.relname AS table
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname <> 'alembic_version'
ORDER BY c.relname
"""
COLUMNS = """
SELECT a.attrelid AS oid, a.attname AS column, a.attnum AS position,
       regexp_replace(format_type(a.atttypid, a.atttypmod), '\\(.*\\)', '') AS type,
       a.attnotnull AS not_null
FROM pg_attribute a
WHERE a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
  AND a.attrelid IN (SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                     WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p'))
ORDER BY a.attrelid, a.attnum
"""
CONSTRAINTS = """
SELECT con.conrelid AS oid, con.contype AS kind, con.conkey AS columns,
       con.confrelid AS parent, con.confkey AS parent_columns,
       pg_get_constraintdef(con.oid) AS definition
FROM pg_constraint con JOIN pg_namespace n ON n.oid = con.connamespace
WHERE n.nspname = 'public' AND con.contype IN ('c', 'f', 'p', 'u')
UNION ALL
SELECT i.indrelid, 'u', i.indkey::int2[], NULL, NULL, pg_get_indexdef(i.indexrelid)
FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND i.indisunique AND i.indpred IS NULL AND i.indexprs IS NULL
"""


@dataclass
class Column:
    name: str
    position: int
    type: str
    not_null: bool
    rows: int = 0
    non_null: int = 0
    distinct: int | None = None
    blank: int | None = None
    values: list[str] = field(default_factory=list)

    @property
    def is_text(self) -> bool:
        return self.type in TEXT_TYPES

    @property
    def comparable(self) -> bool:
        return self.type in COMPARABLE_TYPES


@dataclass
class Table:
    oid: int
    name: str
    columns: list[Column] = field(default_factory=list)
    checks: list[tuple[set[int], str]] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)
    #: child column -> the parent table.column its FK names
    foreign_keys: dict[str, str] = field(default_factory=dict)
    rows: int = 0

    def column(self, name: str) -> Column:
        return next(c for c in self.columns if c.name == name)

    def checks_on(self, column: Column) -> list[str]:
        return [definition for positions, definition in self.checks if column.position in positions]


@dataclass
class Finding:
    kind: str
    table: str
    detail: str


def local_dsn(dsn: str) -> str:
    """Return dsn reachable from here, refusing any host that is not this machine."""
    parts = urlsplit(dsn)
    host = parts.hostname or "localhost"
    if host not in LOCAL_HOSTS:
        raise SystemExit(
            f"refusing to profile {host}: db:profile reads every row, so it runs only on a "
            f"local database (one of {sorted(LOCAL_HOSTS)}), never production"
        )
    if Path("/.dockerenv").exists() and host != CONTAINER_HOST:
        port = f":{parts.port}" if parts.port else ""
        auth = parts.netloc.rpartition("@")[0]
        netloc = f"{auth}@{CONTAINER_HOST}{port}" if auth else f"{CONTAINER_HOST}{port}"
        return urlunsplit(parts._replace(netloc=netloc))
    return dsn


def read_schema(conn: psycopg.Connection[DictRow]) -> dict[int, Table]:
    tables = {int(r["oid"]): Table(int(r["oid"]), str(r["table"])) for r in conn.execute(TABLES)}
    for r in conn.execute(COLUMNS):
        table = tables.get(int(r["oid"]))
        if table is not None:
            table.columns.append(
                Column(str(r["column"]), int(r["position"]), str(r["type"]), bool(r["not_null"]))
            )
    names = {(t.oid, c.position): c.name for t in tables.values() for c in t.columns}
    for r in conn.execute(CONSTRAINTS):
        table = tables.get(int(r["oid"]))
        if table is None:
            continue
        positions = [int(p) for p in r["columns"] or []]
        if r["kind"] == "c":
            table.checks.append((set(positions), str(r["definition"])))
        elif r["kind"] in ("p", "u") and len(positions) == 1 and (table.oid, positions[0]) in names:
            table.keys.add(names[(table.oid, positions[0])])
        elif r["kind"] == "f" and len(positions) == 1:
            parent = tables.get(int(r["parent"]))
            parent_position = int(r["parent_columns"][0])
            if parent is not None and (table.oid, positions[0]) in names:
                table.foreign_keys[names[(table.oid, positions[0])]] = (
                    f"{parent.name}.{names[(parent.oid, parent_position)]}"
                )
    return tables


def measure(conn: psycopg.Connection[DictRow], table: Table) -> None:
    """Fill each column's row, null, distinct and blank counts from every row of the table."""
    parts: list[sql.Composable] = [sql.SQL("count(*) AS rows")]
    for i, column in enumerate(table.columns):
        ident = sql.Identifier(column.name)
        parts.append(sql.SQL("count({}) AS {}").format(ident, sql.Identifier(f"n{i}")))
        if column.comparable:
            parts.append(sql.SQL("count(DISTINCT {}) AS {}").format(ident, sql.Identifier(f"d{i}")))
        if column.is_text:
            parts.append(
                sql.SQL("count(*) FILTER (WHERE btrim({}) = '') AS {}").format(
                    ident, sql.Identifier(f"b{i}")
                )
            )
    query = sql.SQL("SELECT {} FROM {}").format(
        sql.SQL(", ").join(parts), sql.Identifier(table.name)
    )
    row = conn.execute(query).fetchone()
    assert row is not None
    table.rows = int(row["rows"])
    for i, column in enumerate(table.columns):
        column.rows = table.rows
        column.non_null = int(row[f"n{i}"])
        column.distinct = int(row[f"d{i}"]) if f"d{i}" in row else None
        column.blank = int(row[f"b{i}"]) if f"b{i}" in row else None
        if (
            column.is_text
            and column.distinct is not None
            and 0 < column.distinct <= CLOSED_SET_MAX_VALUES
        ):
            column.values = [
                str(v[column.name])[:SHOWN_VALUE_CHARS]
                for v in conn.execute(
                    sql.SQL("SELECT DISTINCT {0} FROM {1} WHERE {0} IS NOT NULL ORDER BY 1").format(
                        sql.Identifier(column.name), sql.Identifier(table.name)
                    )
                )
            ]


def _is_reference(table: Table, column: Column) -> bool:
    """Whether column holds ids: a few users' ids are a few values, not a closed set."""
    return column.name in table.foreign_keys or column.name.endswith("_id")


def column_findings(table: Table) -> list[Finding]:
    out: list[Finding] = []
    if table.rows < MIN_ROWS:
        return out
    for column in table.columns:
        name = f"{column.name} ({column.type})"
        if column.non_null == 0:
            out.append(Finding("ALWAYS-NULL", table.name, f"{name}: null in all {table.rows} rows"))
            continue
        if not column.not_null and column.non_null == table.rows:
            out.append(
                Finding(
                    "NEVER-NULL",
                    table.name,
                    f"{name}: set in all {table.rows} rows, declared nullable",
                )
            )
        if column.distinct == 1 and column.non_null == table.rows and column.name not in table.keys:
            shown = f" = {column.values[0]!r}" if column.values else ""
            out.append(
                Finding(
                    "ONE-VALUE", table.name, f"{name}: one value in all {table.rows} rows{shown}"
                )
            )
        checks = table.checks_on(column)
        if (
            column.is_text
            and column.distinct is not None
            and 2 <= column.distinct <= CLOSED_SET_MAX_VALUES
            and column.non_null >= CLOSED_SET_MIN_ROWS
            and not checks
            and not _is_reference(table, column)
        ):
            out.append(
                Finding(
                    "CLOSED-SET",
                    table.name,
                    f"{name}: {column.distinct} values over {column.non_null} rows, no CHECK: "
                    + ", ".join(repr(v) for v in column.values),
                )
            )
        if (
            column.is_text
            and column.blank == 0
            and column.non_null >= MIN_ROWS
            and not checks
            and not _is_reference(table, column)
        ):
            out.append(
                Finding("NEVER-EMPTY", table.name, f"{name}: never blank, no not-blank CHECK")
            )
    return out


def _sample(conn: psycopg.Connection[DictRow], table: Table, columns: list[Column]) -> pd.DataFrame:
    query = sql.SQL("SELECT {} FROM {} ORDER BY random() LIMIT {}").format(
        sql.SQL(", ").join(
            sql.SQL("{}::text AS {}").format(sql.Identifier(c.name), sql.Identifier(c.name))
            for c in columns
        ),
        sql.Identifier(table.name),
        sql.Literal(FD_SAMPLE_ROWS),
    )
    rows = conn.execute(query).fetchall()
    return pd.DataFrame(rows, columns=[c.name for c in columns]).fillna(NULL_MARK)


def _holds(conn: psycopg.Connection[DictRow], table: Table, lhs: str, rhs: str) -> bool:
    """Whether lhs determines rhs in every row, nulls on the right counted as a value."""
    query = sql.SQL(
        "SELECT 1 FROM {t} WHERE {a} IS NOT NULL GROUP BY {a} "
        "HAVING count(DISTINCT coalesce({b}::text, {null})) > 1 LIMIT 1"
    ).format(
        t=sql.Identifier(table.name),
        a=sql.Identifier(lhs),
        b=sql.Identifier(rhs),
        null=sql.Literal(NULL_MARK),
    )
    return conn.execute(query).fetchone() is None


def dependency_findings(conn: psycopg.Connection[DictRow], table: Table) -> list[Finding]:
    """Find A -> B on a sample with HyFD, keep the ones every row of the table agrees with."""
    candidates = [
        c
        for c in table.columns
        if c.comparable
        and c.type not in TIME_TYPES
        and not (
            c.is_text and not _is_reference(table, c) and (c.distinct or 0) > FD_MAX_TEXT_VALUES
        )
        and c.name not in table.keys
        and c.distinct is not None
        and c.distinct >= 2
        and c.non_null >= MIN_ROWS
    ]
    if table.rows < MIN_ROWS or len(candidates) < 2:
        return []
    frame = _sample(conn, table, candidates)
    algorithm = desbordante.fd.algorithms.HyFD()
    algorithm.load_data(table=frame)
    algorithm.execute(max_lhs=1)
    by_name = {c.name: c for c in candidates}
    found: dict[str, set[str]] = defaultdict(set)
    for fd in algorithm.get_fds():
        lhs_names, rhs = fd.to_name_tuple()
        if len(lhs_names) != 1:
            continue
        lhs = by_name[lhs_names[0]]
        assert lhs.distinct is not None
        if lhs.distinct > FD_MAX_DISTINCT_SHARE * lhs.non_null:
            continue
        if _holds(conn, table, lhs.name, rhs):
            found[lhs.name].add(rhs)
    out: list[Finding] = []
    for lhs, rhs_set in sorted(found.items()):
        for rhs in sorted(rhs_set):
            if lhs in found.get(rhs, set()) and rhs < lhs:
                continue
            both = lhs in found.get(rhs, set())
            arrow = "<->" if both else "->"
            out.append(
                Finding(
                    "DEPENDS",
                    table.name,
                    f"{lhs} {arrow} {rhs} in all {table.rows} rows "
                    f"({by_name[lhs].distinct} vs {by_name[rhs].distinct} distinct)",
                )
            )
    return out


def _distinct_values(conn: psycopg.Connection[DictRow], table: str, column: str) -> pd.DataFrame:
    query = sql.SQL("SELECT DISTINCT {0}::text AS v FROM {1} WHERE {0} IS NOT NULL").format(
        sql.Identifier(column), sql.Identifier(table)
    )
    return pd.DataFrame([r["v"] for r in conn.execute(query)], columns=[column])


def foreign_key_findings(
    conn: psycopg.Connection[DictRow], tables: dict[int, Table]
) -> list[Finding]:
    """Find child id columns whose every value is a parent key (Desbordante Spider), with no FK."""
    parents = [
        (t, c)
        for t in tables.values()
        for c in t.columns
        if c.name in t.keys and c.type in KEY_TYPES and c.non_null > 0
    ]
    children = [
        (t, c)
        for t in tables.values()
        for c in t.columns
        if c.type in KEY_TYPES
        and c.name.endswith("_id")
        and c.name not in t.foreign_keys
        and (c.distinct or 0) >= IND_MIN_DISTINCT
    ]
    if not parents or not children:
        return []
    columns = parents + children
    frames = [_distinct_values(conn, t.name, c.name) for t, c in columns]
    spider = desbordante.ind.algorithms.Spider()
    spider.load_data(tables=frames)
    spider.execute()
    owners: dict[tuple[str, str], list[str]] = defaultdict(list)
    for ind in spider.get_inds():
        lhs, rhs = ind.get_lhs().table_index, ind.get_rhs().table_index
        if lhs < len(parents) or rhs >= len(parents):
            continue
        child_table, child = columns[lhs]
        parent_table, parent = columns[rhs]
        if (child_table.name, child.name) == (parent_table.name, parent.name):
            continue
        owners[(child_table.name, child.name)].append(f"{parent_table.name}.{parent.name}")
    out: list[Finding] = []
    for (table, column), targets in sorted(owners.items()):
        stem = column.removesuffix("_id")
        named = [t for t in targets if t.split(".")[0] in (stem, f"{stem}s", f"{stem}es")]
        shown = named or sorted(targets)
        extra = "" if named or len(targets) == 1 else f" (and {len(targets) - 1} other keys)"
        out.append(
            Finding(
                "NO-FK",
                table,
                f"{column}: every value is in {', '.join(shown[:3])}{extra}, no FK",
            )
        )
    return out


def profile(dsn: str) -> tuple[list[Finding], dict[int, Table]]:
    with psycopg.Connection[DictRow].connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        tables = read_schema(conn)
        findings: list[Finding] = []
        for table in tables.values():
            measure(conn, table)
            findings += column_findings(table)
            findings += dependency_findings(conn, table)
        findings += foreign_key_findings(conn, tables)
    return findings, tables


CONTROL_SCHEMA = """
CREATE TABLE plans (id text PRIMARY KEY, label text NOT NULL);
CREATE TABLE subscriptions (
    id text PRIMARY KEY,
    plan_id text NOT NULL,
    owner_id text NOT NULL REFERENCES plans(id),
    plan_label text NOT NULL,
    note text NOT NULL
);
INSERT INTO plans SELECT 'plan_' || i, 'Plan ' || i FROM generate_series(1, 8) i;
INSERT INTO subscriptions
SELECT 'sub_' || i, 'plan_' || (i % 8 + 1), 'plan_' || (i % 5 + 1), 'Plan ' || (i % 8 + 1), md5(i::text)
FROM generate_series(1, 400) i;
"""


def control(server_dsn: str) -> None:
    """Plant a redundancy and a missing FK in a scratch database; fail unless the profile finds both."""
    admin = urlunsplit(urlsplit(server_dsn)._replace(path="/postgres"))
    scratch = urlunsplit(urlsplit(server_dsn)._replace(path=f"/{CONTROL_DATABASE}"))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(CONTROL_DATABASE)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(CONTROL_DATABASE)))
    try:
        with psycopg.connect(scratch, autocommit=True) as conn:
            conn.execute(CONTROL_SCHEMA)
        findings, _ = profile(scratch)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(CONTROL_DATABASE)))
    seen = {(f.kind, f.table, f.detail.split(" ")[0].rstrip(":")) for f in findings}
    expected = {
        ("DEPENDS", "subscriptions", "plan_id"),
        ("NO-FK", "subscriptions", "plan_id"),
    }
    forbidden = {("NO-FK", "subscriptions", "owner_id"), ("DEPENDS", "subscriptions", "note")}
    missing, wrong = expected - seen, forbidden & seen
    if missing or wrong:
        raise SystemExit(
            f"db:profile control failed: missed {sorted(missing)}, wrongly flagged {sorted(wrong)}; "
            "the profile cannot be trusted until it finds what was planted"
        )
    print(
        "control: the planted redundancy and missing FK were found, the declared FK was not flagged"
    )


KIND_ORDER = (
    "NO-FK",
    "DEPENDS",
    "NEVER-NULL",
    "CLOSED-SET",
    "NEVER-EMPTY",
    "ONE-VALUE",
    "ALWAYS-NULL",
)


def render(findings: list[Finding], tables: dict[int, Table], dsn: str) -> str:
    database = urlsplit(dsn).path.lstrip("/")
    counts = {kind: sum(f.kind == kind for f in findings) for kind in KIND_ORDER}
    lines = [
        "# Schema profile",
        "",
        f"What the rows of `{database}` show against its declared schema, written by `mise db:profile`.",
        f"{len(tables)} tables, {sum(t.rows for t in tables.values())} rows. "
        f"Column findings skip tables under {MIN_ROWS} rows.",
        "",
        "| finding | count |",
        "|---|---|",
        *(f"| {kind} | {count} |" for kind, count in counts.items()),
    ]
    by_table: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        by_table[finding.table].append(finding)
    for table in sorted(by_table):
        rows = next(t.rows for t in tables.values() if t.name == table)
        lines += ["", f"## {table} ({rows} rows)", ""]
        ordered = sorted(by_table[table], key=lambda f: (KIND_ORDER.index(f.kind), f.detail))
        lines += [f"- **{f.kind}** {f.detail}" for f in ordered]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dsn", default=DEFAULT_DSN, help="a local database; never production")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    dsn = local_dsn(args.dsn)
    control(dsn)
    findings, tables = profile(dsn)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # a local dev script, run by the operator on their own arguments
    args.out.write_text(render(findings, tables, args.dsn))  # NOSONAR
    print(
        f"{len(findings)} findings over {len(tables)} tables written to {args.out}", file=sys.stderr
    )


if __name__ == "__main__":
    main()
