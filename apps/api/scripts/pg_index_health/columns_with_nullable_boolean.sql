/*
 * Copyright (c) 2019-2026. Ivan Vakhrushev and others.
 * https://github.com/mfvanek/pg-index-health-sql
 *
 * Licensed under the Apache License 2.0
 */

-- Finds columns of the type 'boolean' that allow null values.
-- Declare such columns as 'not null' (usually with a default value).
-- If a third state is really needed, use an explicit status column instead of null.
--
-- A nullable boolean is a three-state flag, which is usually an oversight.
-- Conditions like 'where not is_active' or 'where is_active = false' silently skip rows with null.
-- Aggregates and 'count(*) filter (...)' may give unexpected results.
-- In applications such a column is mapped to a nullable wrapper type (e.g. 'Boolean' in Java),
-- which can lead to a NullPointerException on auto-unboxing.
select
    pc.oid::regclass::text as table_name,
    col.attnotnull as column_not_null,
    col.atttypid::regtype::text as column_type,
    quote_ident(col.attname) as column_name
from
    pg_catalog.pg_class pc
    inner join pg_catalog.pg_namespace nsp on nsp.oid = pc.relnamespace
    inner join pg_catalog.pg_attribute col on col.attrelid = pc.oid
where
    pc.relkind in ('r', 'p') and
    not pc.relispartition and
    col.attnum > 0 and /* to filter out system columns */
    not col.attisdropped and
    col.atttypid = 'boolean'::regtype and
    not col.attnotnull and
    nsp.nspname = :schema_name_param::text
order by table_name, column_name;
