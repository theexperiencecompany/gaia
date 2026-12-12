/*
 * Copyright (c) 2019-2026. Ivan Vakhrushev and others.
 * https://github.com/mfvanek/pg-index-health-sql
 *
 * Licensed under the Apache License 2.0
 */

-- Finds unique indexes and unique constraints (except primary keys) that have at least one nullable key column
-- and are not declared as "nulls not distinct".
-- In PostgreSQL null is not equal to null, so such an index does not prevent duplicates for rows with null values.
-- For example, unique (email, deleted_at) used for soft deletion allows two active rows with the same email,
-- because both of them have deleted_at = null.
--
-- How to fix:
--   - declare the column as not null;
--   - use "nulls not distinct" (PostgreSQL 15+);
--   - use a partial unique index whose predicate excludes nulls of the nullable key column,
--     e.g. create unique index on t (a, b) where b is not null.
--
-- Returns all key columns of such an index in their original order.
-- Each column is returned as "name,not_null,type", so nullable columns can be identified by the not_null flag.
-- Columns from the include clause are not returned: they are not part of the uniqueness.
-- Expressions are not included in the columns and are not checked: they have no column name (they are stored in indkey as 0).
-- A nullable column referenced in the predicate of a partial index is ignored,
-- since such a predicate usually excludes nulls (e.g. "col is not null").
select
    pi.indrelid::regclass::text as table_name,
    pi.indexrelid::regclass::text as index_name,
    pg_relation_size(pi.indexrelid) as index_size,
    array_agg(quote_ident(col.attname) || ',' || col.attnotnull::text || ',' || col.atttypid::regtype::text order by u.attposition) as columns
from
    pg_catalog.pg_index pi
    inner join pg_catalog.pg_class pc on pc.oid = pi.indexrelid
    inner join pg_catalog.pg_namespace nsp on nsp.oid = pc.relnamespace
    /* only key columns: columns from the include clause (positions from indnkeyatts on) are not part of the uniqueness */
    inner join unnest((pi.indkey::int2[])[0:pi.indnkeyatts - 1]) with ordinality u(attnum, attposition) on true
    inner join pg_catalog.pg_attribute col on col.attrelid = pi.indrelid and col.attnum = u.attnum /* skips expressions (attnum 0) */
where
    nsp.nspname = :schema_name_param::text and
    pi.indisunique and
    not pi.indisprimary and
    not pi.indnullsnotdistinct and
    not pc.relispartition and
    exists (
        select 1
        from pg_catalog.pg_attribute nullable_col
        where
            nullable_col.attrelid = pi.indrelid and
            nullable_col.attnum = any((pi.indkey::int2[])[0:pi.indnkeyatts - 1]) and
            not nullable_col.attnotnull and
            /* skip columns referenced in the predicate of a partial index (e.g. "col is not null"). */
            /* Every column reference in the predicate tree is a VAR node with its attnum */
            (pi.indpred is null or pi.indpred::text !~ (':varattno ' || nullable_col.attnum || ' '))
    )
group by pi.indrelid, pi.indexrelid
order by table_name, index_name;
