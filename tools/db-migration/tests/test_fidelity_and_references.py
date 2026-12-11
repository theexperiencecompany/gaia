from datetime import UTC, date, datetime

from bson import ObjectId
from gaia_db_migration.build import plain
from gaia_db_migration.fidelity import UnfaithfulParseError, parse
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.keys import (
    ARTIFACT_OWNERS,
    BRIEFING_OWNERS,
    CONVERSATION_OWNERS,
    INTEGRATIONS,
    TODO_OWNERS,
    USERS as ALL_USERS,
    WORKFLOW_OWNERS,
    WORKFLOW_RUN_OWNERS,
)
from gaia_db_migration.references import KeyIndex, apply_references
from gaia_db_migration.spec import KeySet, OnMissing, Quarantined, Reference, When
from pydantic import BaseModel, Field, computed_field
import pytest

from app.db.postgresql import Base
from app.models.short_link_models import DeletedTarget, ShortLink

USERS = KeySet("users", ("id",))
PAIRS = KeySet("conversations", ("conversation_id", "user_id"))


class Inner(BaseModel):
    label: str


class Stored(BaseModel):
    name: str
    at: datetime | None = None
    count: float = 0
    inner: Inner | None = None
    tags: list[str] = Field(default_factory=list)
    alias_field: str | None = Field(default=None, alias="aliasField")


def findings(document: dict[str, object], dropped: frozenset[str] = frozenset()) -> set[str]:
    with pytest.raises(UnfaithfulParseError) as raised:
        parse(Stored, document, dropped)
    return {f"{f.path}: {f.reason}" for f in raised.value.findings}


def test_a_faithful_document_parses() -> None:
    parsed = parse(Stored, {"name": "a", "at": datetime(2026, 1, 1), "count": 3, "aliasField": "x"})
    assert parsed.count == 3
    assert parsed.alias_field == "x"


def test_a_field_the_model_drops_is_a_finding() -> None:
    assert findings({"name": "a", "legacy": 1}) == {"legacy: dropped by the model"}


def test_a_nested_field_the_model_drops_is_a_finding() -> None:
    assert findings({"name": "a", "inner": {"label": "l", "old": "x"}}) == {
        "inner.old: dropped by the model"
    }


def test_a_string_the_model_coerces_to_a_date_is_a_finding() -> None:
    assert findings({"name": "a", "at": "2026-01-01T00:00:00Z"}) == {
        "at: value changed by the model"
    }


def test_null_and_empty_unmodelled_values_carry_no_data() -> None:
    assert parse(Stored, {"name": "a", "gone": None, "empty": [], "blank": {}}).name == "a"


def test_a_declared_drop_is_not_a_finding() -> None:
    assert parse(Stored, {"name": "a", "inner": {"label": "l", "old": 1}}, frozenset({"inner.*"}))


def test_a_refused_document_names_the_field() -> None:
    assert findings({"name": 3}) == {"name: string_type"}


def test_naive_and_aware_utc_are_the_same_instant() -> None:
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert parse(Stored, {"name": "a", "at": aware.replace(tzinfo=None)}).at is not None


def index(**keys: set[tuple[str, ...]]) -> KeyIndex:
    known = KeyIndex()
    for table, held in keys.items():
        known.add(USERS if table == "users" else PAIRS, held)
    return known


def test_a_dangling_cascade_reference_quarantines_the_document() -> None:
    with pytest.raises(Quarantined, match="orphan: drop user_id -> users"):
        apply_references(
            {"user_id": "gone"},
            [Reference(("user_id",), USERS, OnMissing.DROP)],
            index(users={("u1",)}),
        )


def test_a_dangling_set_null_reference_becomes_null_and_is_counted() -> None:
    known = index(users={("u1",)})
    reference = Reference(("owner_id",), USERS, OnMissing.NULL)
    resolved = apply_references({"owner_id": "gone"}, [reference], known)
    assert resolved == {"owner_id": None}
    assert known.resolved[reference.name] == 1


def test_a_live_or_absent_reference_is_kept() -> None:
    known = index(users={("u1",)})
    reference = Reference(("user_id",), USERS, OnMissing.DROP)
    assert apply_references({"user_id": "u1"}, [reference], known) == {"user_id": "u1"}
    assert apply_references({"user_id": None}, [reference], known) == {"user_id": None}


def test_prune_removes_only_the_dangling_ids() -> None:
    known = index(users={("u1",), ("u2",)})
    reference = Reference(("failed",), USERS, OnMissing.PRUNE)
    assert apply_references({"failed": ["u1", "gone", "u2"]}, [reference], known) == {
        "failed": ["u1", "u2"]
    }


def test_drop_item_removes_only_the_list_items_naming_a_missing_row() -> None:
    accounts = KeySet("user_integration_accounts", ("id",))
    known = KeyIndex(keys={accounts: {("a1",)}})
    reference = Reference(("watches.account_id",), accounts, OnMissing.DROP_ITEM)
    document = {
        "watches": [
            {"id": 1, "account_id": "a1"},
            {"id": 2, "account_id": "gone"},
            {"id": 3, "account_id": None},
        ]
    }

    assert apply_references(document, [reference], known) == {
        "watches": [{"id": 1, "account_id": "a1"}, {"id": 3, "account_id": None}]
    }


def test_drop_item_reaches_a_list_inside_a_sub_document_and_leaves_the_stored_one_alone() -> None:
    todos = KeySet("todos", ("id",))
    known = KeyIndex(keys={todos: {("t1",)}})
    reference = Reference(("prefs.grants.todo_id",), todos, OnMissing.DROP_ITEM)
    stored = {"prefs": {"mode": "ask", "grants": [{"todo_id": "t1"}, {"todo_id": "gone"}]}}
    document = {**stored}

    assert apply_references(document, [reference], known) == {
        "prefs": {"mode": "ask", "grants": [{"todo_id": "t1"}]}
    }
    assert stored["prefs"]["grants"] == [{"todo_id": "t1"}, {"todo_id": "gone"}]
    assert known.resolved[reference.name] == 1


def test_a_composite_reference_must_match_every_column() -> None:
    known = index(conversations={("c1", "u1")})
    reference = Reference(("conversation_id", "user_id"), PAIRS, OnMissing.DROP)
    assert apply_references({"conversation_id": "c1", "user_id": "u1"}, [reference], known)
    with pytest.raises(Quarantined):
        apply_references({"conversation_id": "c1", "user_id": "u2"}, [reference], known)


def test_a_dangling_owned_set_null_reference_clears_the_id_and_keeps_the_owner() -> None:
    known = index(conversations={("c1", "u1")})
    reference = Reference(("conversation_id", "user_id"), PAIRS, OnMissing.NULL)
    assert apply_references({"conversation_id": "c1", "user_id": "u2"}, [reference], known) == {
        "conversation_id": None,
        "user_id": "u2",
    }


def test_a_deferred_reference_waits_for_the_link_pass_unless_asked() -> None:
    known = index(users=set())
    reference = Reference(("user_id",), USERS, OnMissing.NULL, deferred="user_id")
    assert apply_references({"user_id": "gone"}, [reference], known) == {"user_id": "gone"}
    assert apply_references({"user_id": "gone"}, [reference], known, include_deferred=True) == {
        "user_id": None
    }


def test_an_unloaded_target_fails_loud() -> None:
    with pytest.raises(KeyError):
        apply_references(
            {"user_id": "u1"}, [Reference(("user_id",), USERS, OnMissing.DROP)], KeyIndex()
        )


class _Members(BaseModel):
    member_ids: set[str]


def test_a_list_stored_in_any_order_parses_faithfully_into_a_set() -> None:
    assert parse(_Members, {"member_ids": ["b", "a", "c"]}).member_ids == {"a", "b", "c"}


def test_a_duplicate_a_set_collapses_is_named() -> None:
    with pytest.raises(UnfaithfulParseError, match="member_ids: duplicates dropped by the model"):
        parse(_Members, {"member_ids": ["a", "b", "a"]})


class _Call(BaseModel):
    error_family: str | None = None

    @computed_field  # type: ignore[prop-decorator]  # pydantic’s computed_field over @property trips mypy’s prop-decorator check
    @property
    def status(self) -> str:
        return "ok" if self.error_family is None else "error"


def test_a_stored_value_the_model_now_derives_moves_when_the_derivation_agrees() -> None:
    assert parse(_Call, {"error_family": "timeout", "status": "error"}).status == "error"


def test_a_stored_value_the_derivation_contradicts_is_named() -> None:
    with pytest.raises(UnfaithfulParseError, match="status: value changed by the model"):
        parse(_Call, {"error_family": None, "status": "error"})


class _Day(BaseModel):
    day: date


def test_a_day_stored_as_iso_text_parses_faithfully_into_a_date() -> None:
    assert parse(_Day, {"day": "2026-12-06"}).day == date(2026, 12, 6)


def test_a_day_is_written_back_to_mongo_as_its_iso_text() -> None:
    assert plain({"day": date(2026, 12, 6), "at": datetime(2026, 12, 6, tzinfo=UTC)}) == {
        "day": "2026-12-06",
        "at": datetime(2026, 12, 6, tzinfo=UTC),
    }


SHORT_LINKS = next(spec for spec in SPECS if spec.collection == "short_links")
OWNED_KEYS = (
    TODO_OWNERS,
    BRIEFING_OWNERS,
    WORKFLOW_RUN_OWNERS,
    ARTIFACT_OWNERS,
    CONVERSATION_OWNERS,
)


def link(target: dict[str, object]) -> dict[str, object]:
    return {"slug": "s1", "user_id": "u1", "target": target}


def short_link_index(**held: set[tuple[str, ...]]) -> KeyIndex:
    """Every key set the short_links spec names, empty unless held (by table name)."""
    known = KeyIndex()
    known.add(ALL_USERS, {("u1",)})
    for keys in OWNED_KEYS:
        known.add(keys, held.get(keys.table, set()))
    return known


def test_a_when_reference_ignores_a_document_of_another_kind() -> None:
    known = short_link_index(briefings={("b1", "u1")})
    reference = Reference(
        ("target.id", "user_id"),
        TODO_OWNERS,
        OnMissing.NULL,
        when=When("target.type", "todo_deliverable"),
    )
    document = link({"type": "briefing", "id": "b1"})

    assert apply_references(document, [reference], known) == link({"type": "briefing", "id": "b1"})
    assert not known.resolved


def test_a_when_reference_applies_to_a_document_of_its_kind() -> None:
    known = short_link_index()
    reference = Reference(
        ("target.id", "user_id"),
        TODO_OWNERS,
        OnMissing.NULL,
        when=When("target.type", "todo_deliverable"),
    )

    apply_references(link({"type": "todo_deliverable", "id": "t1"}), [reference], known)

    assert known.resolved[reference.name] == 1
    assert "todo_deliverable" in reference.name


def test_a_dangling_record_target_is_cleared_to_its_kind_and_keeps_the_owner() -> None:
    known = short_link_index()
    for kind in ("todo_deliverable", "briefing", "workflow_run", "openui_artifact"):
        document = link({"type": kind, "id": "gone"})

        resolved = apply_references(document, SHORT_LINKS.references, known)

        assert resolved == link({"type": kind})
        assert isinstance(ShortLink.model_validate(resolved).target, DeletedTarget)


def test_a_dangling_workspace_file_target_is_cleared_to_its_kind_and_path() -> None:
    document = link({"type": "workspace_file", "conversation_id": "c1", "path": "a/b.md"})

    resolved = apply_references(document, SHORT_LINKS.references, short_link_index())

    assert resolved == link({"type": "workspace_file", "path": "a/b.md"})
    assert ShortLink.model_validate(resolved).target == DeletedTarget(
        type="workspace_file", path="a/b.md"
    )


def test_a_cleared_short_link_moves_with_a_null_target_key_and_its_owner() -> None:
    document = apply_references(
        link({"type": "briefing", "id": "gone"}), SHORT_LINKS.references, short_link_index()
    )

    moved = SHORT_LINKS.move({**document, "created_at": datetime(2026, 1, 1, tzinfo=UTC)})

    (row,) = moved.rows["short_links"]
    assert row["user_id"] == "u1"
    assert row["target_briefing_id"] is None


def test_a_live_short_link_target_is_kept() -> None:
    known = short_link_index(
        todos={("t1", "u1")}, briefings={("b1", "u1")}, conversations={("c1", "u1")}
    )
    for target in (
        {"type": "todo_deliverable", "id": "t1"},
        {"type": "briefing", "id": "b1"},
        {"type": "workspace_file", "conversation_id": "c1", "path": "a.md"},
    ):
        assert apply_references(link(target), SHORT_LINKS.references, known) == link(target)
    assert not known.resolved


def test_another_owners_target_is_not_live() -> None:
    known = short_link_index(todos={("t1", "u2")})

    resolved = apply_references(
        link({"type": "todo_deliverable", "id": "t1"}), SHORT_LINKS.references, known
    )

    assert resolved == link({"type": "todo_deliverable"})


def test_a_nested_notification_reference_clears_by_removing_its_key() -> None:
    known = short_link_index()
    reference = Reference(("original_request.conversation_id",), ALL_USERS, OnMissing.NULL)
    document = {"original_request": {"conversation_id": "gone", "text": "x"}}

    assert apply_references(document, [reference], known) == {"original_request": {"text": "x"}}


NOTIFICATIONS = next(spec for spec in SPECS if spec.collection == "notifications")


def notification(details: dict[str, object]) -> dict[str, object]:
    return {
        "_id": ObjectId(),
        "id": "n1",
        "user_id": "u1",
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "status": "delivered",
        "channels": [],
        "original_request": {
            "id": "n1",
            "user_id": "u1",
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "source": "workflow_completed",
            "content": {"title": "t", "body": "b"},
            "details": details,
        },
    }


def notification_index(**held: set[tuple[str, ...]]) -> KeyIndex:
    """Every key set the notifications spec names, empty unless held (by table name)."""
    known = KeyIndex()
    for reference in NOTIFICATIONS.references:
        known.add(reference.target, held.get(reference.target.table, set()))
    known.add(ALL_USERS, {("u1",)})
    return known


def test_a_notification_naming_a_deleted_row_moves_with_that_id_null() -> None:
    details = {"kind": "workflow_completed", "workflow_id": "w1", "conversation_id": "gone"}
    known = notification_index(workflows={("w1", "u1")})

    document = apply_references(notification(details), NOTIFICATIONS.references, known)
    moved = NOTIFICATIONS.move(document)

    (row,) = moved.rows["notifications"]
    assert (row["request_workflow_id"], row["request_details_conversation_id"]) == ("w1", None)
    assert row["request_details"] == {
        "kind": "workflow_completed",
        "workflow_id": None,
        "conversation_id": None,
    }


def test_a_notification_naming_another_users_row_moves_with_that_id_null() -> None:
    details = {"kind": "approval", "conversation_id": "c1", "approval_id": "a1"}
    known = notification_index(
        approval_ledger={("a1", "u2")}, conversations={("c1", "u1"), ("c1",)}
    )

    document = apply_references(notification(details), NOTIFICATIONS.references, known)
    (row,) = NOTIFICATIONS.move(document).rows["notifications"]

    assert (row["request_approval_id"], row["request_details_conversation_id"]) == (None, "c1")


WAITS = next(spec for spec in SPECS if spec.collection == "waits")
WAIT_KEYS = (INTEGRATIONS, WORKFLOW_OWNERS, CONVERSATION_OWNERS, TODO_OWNERS)
WORKFLOW_ID = "6812f0b3c9a14e2b7d5a9101"


def wait(**fields: object) -> dict[str, object]:
    return {
        "_id": "6812f0b3c9a14e2b7d5a9100",
        "user_id": "u1",
        "condition": "integration_connected",
        "subject_id": "gmail",
        "subject_name": "Gmail",
        "waiter": "chat",
        "waiter_id": "c1",
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        **fields,
    }


def wait_index(**held: set[tuple[str, ...]]) -> KeyIndex:
    """Every key set the waits spec names, empty unless held (by table name)."""
    known = KeyIndex()
    known.add(ALL_USERS, {("u1",)})
    for keys in WAIT_KEYS:
        known.add(keys, held.get(keys.table, set()))
    return known


def normalised_wait(document: dict[str, object]) -> dict[str, object]:
    for normaliser in WAITS.normalisers:
        document = normaliser(document)
    return document


def test_a_draft_trigger_wait_mongo_kept_under_the_workflow_condition_gets_its_own() -> None:
    draft = wait(
        condition="workflow_trigger_configured", subject_id="9b2c1f5e-1d1f-4c0e-8f1b-2e6c7d1a9f00"
    )

    assert normalised_wait(draft)["condition"] == "draft_trigger_configured"
    workflow = wait(condition="workflow_trigger_configured", subject_id=WORKFLOW_ID)
    assert normalised_wait(workflow)["condition"] == "workflow_trigger_configured"


def test_a_wait_on_a_live_subject_for_a_live_waiter_moves_to_the_columns_of_its_kinds() -> None:
    document = wait(condition="workflow_trigger_configured", subject_id=WORKFLOW_ID)
    known = wait_index(workflows={(WORKFLOW_ID, "u1")}, conversations={("c1", "u1")})

    moved = WAITS.move(apply_references(normalised_wait(document), WAITS.references, known))

    (row,) = moved.rows["waits"]
    assert (row["subject_workflow_id"], row["waiter_conversation_id"]) == (WORKFLOW_ID, "c1")


@pytest.mark.parametrize(
    "fields",
    [
        {"subject_id": "gone"},
        {"condition": "workflow_trigger_configured", "subject_id": "6812f0b3c9a14e2b7d5a9fff"},
        {"condition": "question_answered", "subject_id": "gone"},
        {"waiter_id": "gone"},
        {"waiter": "todo", "waiter_id": "gone"},
        {"waiter": "workflow", "waiter_id": "gone"},
    ],
    ids=["integration", "workflow", "question-chat", "chat", "todo", "workflow-waiter"],
)
def test_a_wait_on_or_for_a_row_that_is_gone_goes_with_it(fields: dict[str, object]) -> None:
    known = wait_index(
        integrations={("gmail",)},
        conversations={("c1", "u1")},
        workflows={(WORKFLOW_ID, "u1")},
    )

    with pytest.raises(Quarantined, match="orphan"):
        apply_references(normalised_wait(wait(**fields)), WAITS.references, known)


def test_a_draft_trigger_wait_names_no_row_and_moves_as_its_draft() -> None:
    draft_id = "9b2c1f5e-1d1f-4c0e-8f1b-2e6c7d1a9f00"
    document = wait(condition="workflow_trigger_configured", subject_id=draft_id)

    resolved = apply_references(
        normalised_wait(document), WAITS.references, wait_index(conversations={("c1", "u1")})
    )

    (row,) = WAITS.move(resolved).rows["waits"]
    assert (row["condition"], row["subject_draft_id"]) == ("draft_trigger_configured", draft_id)


USERS_SPEC = next(spec for spec in SPECS if spec.collection == "users")


def test_a_users_child_rows_set_only_columns_their_table_has() -> None:
    created = datetime(2026, 1, 1, tzinfo=UTC)
    document = {
        "_id": ObjectId("6a1008534efbb8df2fbab520"),
        "email": "someone@example.com",
        "name": "Someone",
        "created_at": created,
        "updated_at": created,
        "nurture": {
            "completed_steps": ["day_1", "day_3"],
            "history": [{"step": "day_1", "at": created, "status": "sent"}],
        },
    }

    moved = USERS_SPEC.move(document)

    for table_name, rows in moved.rows.items():
        columns = set(Base.metadata.tables[table_name].c.keys())
        for row in rows:
            assert set(row) <= columns, (table_name, sorted(set(row) - columns))
    assert len(moved.rows["user_nurture_events"]) == 2


LLM_CALLS = next(spec for spec in SPECS if spec.collection == "llm_calls")


def test_a_call_stored_with_fractional_milliseconds_and_the_old_backfill_flag_moves() -> None:
    document = {
        "_id": ObjectId("6a1008534efbb8df2fbab521"),
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "agent_name": "comms_agent",
        "background": False,
        "charge_to_budget": True,
        "model_requested": "m",
        "input_tokens": 10,
        "output_tokens": 5,
        "cost_usd": 0.01,
        "cost_source": "provider",
        "duration_ms": 1234.6,
        "backfilled": False,
    }

    for normaliser in LLM_CALLS.normalisers:
        document = normaliser(document)
    (row,) = LLM_CALLS.move(document).rows["llm_calls"]

    assert row["duration_ms"] == 1235
    assert row["backfill_key"] is None


def test_a_deferred_reference_cannot_drop_its_document() -> None:
    with pytest.raises(ValueError, match="deferred"):
        Reference(("todo_id",), KeySet("todos", ("id",)), OnMissing.DROP, deferred="todo_id")
