"""The timeline: what happened for each user, in order, why, and what caused it. Only code writes it.

Two writers fill it. The trigger function here writes the changes other tables declare
(timeline_rules.py), in the change's own transaction. app/services/timeline writes work that has
no row of its own: jobs, app events, tool calls and messages.
"""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, Identity, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped

from app.constants.timeline import Result, Who, Why
from app.db.postgresql import Base
from app.db.tables.column_kinds import own_handle
from app.db.tables.columns import (
    AwareDateTime,
    created_at_column,
    jsonb,
    mapped_column,
    members,
    one_of,
    user_id_column,
)
from app.db.timeline_rules import NotRecorded

_WHAT_SHAPE = r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$"


class TimelineEntryRow(Base):
    """One thing that happened for a user: what, who did it, how it ended, why, and what caused it."""

    __tablename__ = "timeline_entries"
    timeline = NotRecorded("it is the timeline")

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[str] = user_id_column()
    at: Mapped[datetime] = created_at_column()
    what: Mapped[str] = mapped_column(
        Text, nullable=False, comment="noun.verb; the noun says what kind of thing on_id names"
    )
    who: Mapped[str] = mapped_column(Text, nullable=False)
    on_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    on_name: Mapped[str | None] = mapped_column(
        Text, comment="What the user calls it, as it was called then"
    )
    result: Mapped[str] = mapped_column(Text, nullable=False)
    why: Mapped[str | None] = mapped_column(Text)
    key: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="What it is known by: how the end of a piece of work finds this entry, and how what"
        " it caused names it",
    )
    cause: Mapped[str | None] = mapped_column(
        Text, comment="The key of this user's entry that caused this one"
    )
    due_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When it should have started, where something set a time"
    )
    ends_by: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="When an open entry is taken for dead; NULL while a person holds it",
    )
    ended_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    tries: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    details: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="Counts, values before and after, and an error's own code and message; read whole",
    )

    __table_args__ = (
        UniqueConstraint("user_id", "key"),
        CheckConstraint(f"what ~ '{_WHAT_SHAPE}'", name="what_noun_verb"),
        one_of("who", members(Who)),
        one_of("result", members(Result)),
        one_of("why", members(Why)),
        CheckConstraint("(result = 'open') = (ended_at IS NULL)", name="ended_whole"),
        Index("ix_timeline_entries_user_id_at", "user_id", "at"),
        Index("ix_timeline_entries_user_id_cause", "user_id", "cause"),
        Index("ix_timeline_entries_user_id_on_id_at", "user_id", "on_id", "at"),
        Index("ix_timeline_entries_at", "at"),
        Index("ix_timeline_entries_ends_by_open", "ends_by", postgresql_where="result = 'open'"),
        Index(
            "ix_timeline_entries_user_id_at_problems",
            "user_id",
            "at",
            postgresql_where="result NOT IN ('done', 'nothing')",
        ),
    )


CREATE_TIMELINE_FUNCTIONS: tuple[str, ...] = (
    """
CREATE FUNCTION timeline_value(value jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path = '' AS $$
    SELECT CASE WHEN length(value::text) > 300
        THEN to_jsonb(left(value #>> '{}', 300) || '...')
        ELSE nullif(value, 'null'::jsonb) END
$$
""",
    """
CREATE FUNCTION timeline_take(source jsonb, written jsonb) RETURNS text LANGUAGE plpgsql STABLE SET search_path = '' AS $$
DECLARE
    taken text := written #>> string_to_array(source ->> 'column', '.');
BEGIN
    IF taken IS NOT NULL AND source ? 'table' THEN
        EXECUTE format(
            'SELECT to_jsonb(named) #>> string_to_array($2, ''.'') FROM public.%I AS named WHERE %I = $1',
            source ->> 'table', source ->> 'key'
        ) INTO taken USING taken, source ->> 'take';
    END IF;
    RETURN taken;
END
$$
""",
    """
CREATE FUNCTION timeline_record() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
    spec jsonb := TG_ARGV[0]::jsonb;
    was jsonb := to_jsonb(OLD);
    is_now jsonb := to_jsonb(NEW);
    written jsonb := coalesce(is_now, was);
    acting jsonb := coalesce(nullif(current_setting('gaia.timeline', true), ''), '{}')::jsonb;
    acted_by text := coalesce(acting ->> 'who', 'system');
    owner text;
    moved jsonb;
    named jsonb;
    state text;
    ended text;
    reason text;
    failure text;
    entry_key text;
BEGIN
    IF public.row_triggers_suspended() THEN
        RETURN NULL;
    END IF;
    owner := public.timeline_take(spec -> 'owner', written);
    -- A deleted user's rows go with them, and nobody is left to read about it.
    IF owner IS NULL OR NOT EXISTS (SELECT 1 FROM public.users WHERE users.id = owner) THEN
        RETURN NULL;
    END IF;

    IF spec ->> 'form' = 'change' THEN
        SELECT jsonb_object_agg(col, jsonb_strip_nulls(jsonb_build_object(
            'from', public.timeline_value(was -> col), 'to', public.timeline_value(is_now -> col))))
        INTO moved
        FROM jsonb_array_elements_text(
            coalesce(spec -> 'values', '[]') || CASE WHEN acted_by IN ('schedule', 'system')
                AND TG_OP = 'UPDATE' THEN '[]' ELSE coalesce(spec -> 'schedule', '[]') END) AS col
        WHERE nullif(was -> col, 'null') IS DISTINCT FROM nullif(is_now -> col, 'null');
        SELECT jsonb_agg(col) INTO named
        FROM jsonb_array_elements_text(spec -> 'mentions') AS col
        WHERE TG_OP = 'UPDATE' AND (was -> col) IS DISTINCT FROM (is_now -> col);
        IF TG_OP = 'UPDATE' AND moved IS NULL AND named IS NULL THEN
            RETURN NULL;
        END IF;
        IF TG_OP = 'DELETE' AND spec -> 'keeps_name' IS NULL THEN
            UPDATE public.timeline_entries SET
                on_name = NULL, details = details - 'values' - 'changed' - 'message'
            WHERE timeline_entries.user_id = owner AND timeline_entries.on_id = written ->> (spec ->> 'id');
        END IF;
        INSERT INTO public.timeline_entries
            (user_id, what, who, on_id, on_name, result, key, cause, ended_at, details)
        VALUES (
            owner,
            (spec ->> 'noun') || CASE TG_OP
                WHEN 'INSERT' THEN '.created' WHEN 'UPDATE' THEN '.changed' ELSE '.deleted' END,
            acted_by,
            written ->> (spec ->> 'id'),
            CASE WHEN TG_OP <> 'DELETE' OR spec -> 'keeps_name' IS NOT NULL
                THEN left(public.timeline_take(spec -> 'name', written), 300) END,
            'done', 'change:' || gen_random_uuid(), acting ->> 'cause', now(),
            CASE WHEN TG_OP <> 'DELETE' OR spec -> 'keeps_name' IS NOT NULL
                THEN jsonb_strip_nulls(jsonb_build_object('values', moved, 'changed', named)) ELSE '{}' END
        );
        RETURN NULL;
    END IF;

    SELECT (spec ->> 'what') || ':' || string_agg(written ->> col, ':' ORDER BY place) INTO entry_key
    FROM jsonb_array_elements_text(spec -> 'key') WITH ORDINALITY AS listed (col, place);
    IF TG_OP = 'DELETE' THEN
        UPDATE public.timeline_entries SET
            result = CASE WHEN acted_by = 'system' THEN 'refused' ELSE 'done' END,
            why = CASE WHEN acted_by = 'system' THEN 'never_answered' END,
            ended_at = now(), ends_by = NULL
        WHERE timeline_entries.user_id = owner AND timeline_entries.key = entry_key
            AND timeline_entries.result = 'open';
        RETURN NULL;
    END IF;

    SELECT written ->> col INTO state
    FROM jsonb_array_elements_text(spec -> 'state') WITH ORDINALITY AS listed (col, place)
    WHERE written ->> col IS NOT NULL ORDER BY place LIMIT 1;
    -- A status nobody mapped is told as unproven, never as a success, and never blocks the write.
    ended := coalesce(
        CASE WHEN (written ->> (spec -> 'overruled' ->> 0))::boolean THEN spec -> 'overruled' ->> 1 END,
        spec -> 'results' ->> coalesce(state, ''),
        CASE WHEN state IS NOT NULL THEN spec -> 'results' ->> '*' END,
        'unconfirmed'
    );
    reason := coalesce(
        spec -> 'reasons' ->> (written ->> (spec ->> 'reason')),
        spec -> 'state_reasons' ->> coalesce(state, ''),
        CASE WHEN ended = 'failed' THEN 'unknown' END
    );
    failure := left(written ->> (spec ->> 'error'), 500);
    SELECT jsonb_object_agg(col, public.timeline_value(written #> string_to_array(col, '.')))
    INTO moved
    FROM jsonb_array_elements_text(spec -> 'values') AS col
    WHERE nullif(written #> string_to_array(col, '.'), 'null') IS NOT NULL;
    INSERT INTO public.timeline_entries AS entry
        (user_id, at, what, who, on_id, on_name, result, why, key, cause, due_at, ends_by, ended_at, details)
    VALUES (
        owner,
        coalesce((written ->> (spec ->> 'started'))::timestamptz, now()),
        spec ->> 'what',
        coalesce(acting ->> 'started', 'system'),
        written ->> (spec ->> 'id'),
        left(public.timeline_take(spec -> 'name', written), 300),
        ended,
        reason,
        entry_key,
        acting ->> 'cause',
        (written ->> (spec ->> 'due'))::timestamptz,
        CASE WHEN ended = 'open' THEN
            coalesce((written ->> (spec ->> 'started'))::timestamptz, now())
                + make_interval(secs => (spec ->> 'may_take')::float) END,
        CASE WHEN ended <> 'open' THEN
            coalesce((written ->> (spec ->> 'ended'))::timestamptz, now()) END,
        jsonb_strip_nulls(jsonb_build_object('about', moved, 'message', failure))
    )
    ON CONFLICT (user_id, key) DO UPDATE SET
        result = excluded.result, why = excluded.why, ended_at = excluded.ended_at,
        ends_by = excluded.ends_by, details = entry.details || excluded.details;
    RETURN NULL;
END
$$
""",
    "COMMENT ON FUNCTION timeline_value(jsonb) IS "
    "'A stored value as the timeline keeps it: null for a JSON null, cut when it is long'",
    "COMMENT ON FUNCTION timeline_take(jsonb, jsonb) IS "
    "'The owner or name of a written row, read from its own column or from the row that column names'",
    "COMMENT ON FUNCTION timeline_record() IS "
    "'Writes the timeline entry a table declared for the row that was written'",
)
DROP_TIMELINE_FUNCTIONS: tuple[str, ...] = (
    "DROP FUNCTION timeline_record()",
    "DROP FUNCTION timeline_take(jsonb, jsonb)",
    "DROP FUNCTION timeline_value(jsonb)",
)
