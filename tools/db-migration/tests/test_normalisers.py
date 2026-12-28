from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import cast

from bson import ObjectId
from gaia_db_migration.fidelity import parse
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.automation import (
    AUTOMATION_SPECS,
    close_dead_run,
    disabled_integration_trigger_stays_off,
    drop_refused_fire,
    explore_templates_inactive,
    playbook_authored_run,
    playbook_steps_today,
    retired_trigger_to_successor,
    run_end_reason,
    run_mode_from,
    skill_updated_at,
    trace_without_subagent,
    workflow_delivery_from_notify_flag,
    workflow_origin,
    workflow_prompt_from_description,
    workflow_schedule_in_trigger,
    workflow_steps_today,
    workflow_trigger_today,
)
from gaia_db_migration.mapping.briefings import (
    refuse_legacy_schedule,
    scout_watch_leftovers,
    wind_down_cleared,
)
from gaia_db_migration.mapping.content import (
    details_from_metadata,
    notification_channels_unique,
    notification_request_today,
    notification_status_derived,
    snapshot_published_at,
)
from gaia_db_migration.mapping.conversations import (
    CONVERSATION_SPEC,
    conversation_created_at,
    conversation_metadata,
    refuse_unflushed_outbox,
    tool_data_empty_as_null,
)
from gaia_db_migration.mapping.identity import (
    USER_SPECS,
    canonical_user_email,
    global_instructions,
    gmail_scan_as_column,
    inactive_email_count_from_sends,
    known_chat_channels,
    onboarding_today,
    platform_link_times,
    platform_links_as_records,
    scope_as_integration,
    user_children,
    without_children,
)
from gaia_db_migration.mapping.integrations import (
    refuse_legacy_connected_account,
    refuse_public_without_slug,
)
from gaia_db_migration.mapping.leaf import (
    LEAF_SPECS,
    file_type_from_content_type,
    held_source_by_kind,
    llm_call_without_usage_failed,
    ownerless_call_names_no_run,
    shape_scope_as_integration,
)
from gaia_db_migration.mapping.productivity import (
    asana_project_gid,
    surplus_inboxes,
    todo_activity_at,
    todo_completion_in_step,
    todo_delivery_from_notify_flag,
    todo_watch_asana,
    todo_watches_in_read_order,
)
from gaia_db_migration.normalise import (
    backfill_created_at,
    backfill_updated_at,
    default_fields,
    drop_fields,
    iso_dates,
    null_empty,
    parse_iso,
)
from gaia_db_migration.pipeline import prepare
from gaia_db_migration.plan import load_order
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import Quarantined, Superseded
from pymongo.database import Database
import pytest

from app.models.conversation_models import ConversationDocument
from app.models.user_models import UserDocument
from app.services.workflow.execution_service import WorkflowFireInterrupted, WorkflowFireTimedOut

T0 = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
OID = ObjectId("694d0b9fbfd9a1b7237e7e8f")


# ---- generic ----


def test_backfill_updated_at_takes_created_at_then_the_id_time() -> None:
    assert backfill_updated_at({"_id": OID, "created_at": T0})["updated_at"] == T0
    assert backfill_updated_at({"_id": OID})["updated_at"] == OID.generation_time
    assert (
        backfill_updated_at({"_id": OID, "updated_at": T0, "created_at": None})["updated_at"] == T0
    )


def test_backfill_created_at_dates_a_missing_one_by_the_id_and_keeps_a_stored_one() -> None:
    assert backfill_created_at({"_id": OID})["created_at"] == OID.generation_time
    assert (
        backfill_created_at({"_id": OID, "created_at": None})["created_at"] == OID.generation_time
    )
    assert backfill_created_at({"_id": OID, "created_at": T0})["created_at"] == T0
    with pytest.raises(Quarantined):
        backfill_created_at({"_id": "not-an-object-id"})


def test_a_send_recorded_before_the_counter_counts_as_one() -> None:
    assert (
        inactive_email_count_from_sends({"last_inactive_email_sent": T0})["inactive_email_count"]
        == 1
    )
    assert inactive_email_count_from_sends({})["inactive_email_count"] == 0
    assert (
        inactive_email_count_from_sends(
            {"last_inactive_email_sent": T0, "inactive_email_count": 2}
        )["inactive_email_count"]
        == 2
    )


def test_the_gmail_scan_state_becomes_its_column() -> None:
    stored = {"integration_scan_states": {"gmail": {"last_scan_timestamp": T0}}}
    assert gmail_scan_as_column(stored) == {"gmail_scanned_at": T0}
    assert gmail_scan_as_column({"integration_scan_states": None}) == {}


def test_a_chat_channel_priority_keeps_only_the_bot_platforms() -> None:
    stored = {"chat_channel_priority": ["telegram", "web", "slack"]}
    assert known_chat_channels(stored) == {"chat_channel_priority": ["telegram", "slack"]}
    assert known_chat_channels({"chat_channel_priority": None}) == {"chat_channel_priority": None}


def test_blank_name_and_picture_become_null() -> None:
    assert null_empty("name", "picture")({"name": "", "picture": "", "email": "a@b.co"}) == {
        "name": None,
        "picture": None,
        "email": "a@b.co",
    }


def test_a_scan_state_for_another_integration_is_refused() -> None:
    with pytest.raises(ValueError, match="integration_scan_states"):
        gmail_scan_as_column({"integration_scan_states": {"outlook": {}}})


def test_backfill_updated_at_refuses_an_undatable_document() -> None:
    with pytest.raises(Quarantined):
        backfill_updated_at({"_id": "uuid-not-an-object-id"})


def test_parse_iso_reads_z_and_offsets_as_aware_utc() -> None:
    assert parse_iso("2025-12-25T09:35:21.000Z", "f") == datetime(
        2025, 12, 25, 9, 35, 21, tzinfo=UTC
    )
    assert parse_iso("2025-12-25T09:35:21", "f") == datetime(2025, 12, 25, 9, 35, 21, tzinfo=UTC)
    assert parse_iso(T0, "f") is T0
    assert parse_iso(None, "f") is None


def test_parse_iso_refuses_text_that_is_no_timestamp() -> None:
    with pytest.raises(Quarantined, match="f: not an ISO-8601"):
        parse_iso("tomorrow", "f")
    with pytest.raises(Quarantined, match="f: neither"):
        parse_iso(3, "f")


def test_iso_dates_parses_only_the_named_fields_present() -> None:
    parsed = iso_dates("a", "b")({"a": "2026-01-02T03:04:05+00:00", "c": "x"})
    assert parsed == {"a": T0, "c": "x"}


def test_drop_and_default_fields() -> None:
    assert drop_fields("x")({"x": 1, "y": 2}) == {"y": 2}
    assert default_fields(n=0)({"n": None}) == {"n": 0}
    assert default_fields(n=0)({"n": 5}) == {"n": 5}


# ---- users ----


def test_null_empty_nulls_only_the_named_empty_strings() -> None:
    rewrite = null_empty("owner_run_type", "owner_id")
    assert rewrite({"owner_run_type": "", "owner_id": "", "summary": ""}) == {
        "owner_run_type": None,
        "owner_id": None,
        "summary": "",
    }
    assert rewrite({"owner_run_type": "todo", "owner_id": "t1"}) == {
        "owner_run_type": "todo",
        "owner_id": "t1",
    }


def test_canonical_user_email_lowercases_and_trims() -> None:
    assert canonical_user_email({"email": " Ana@Example.COM "}) == {"email": "ana@example.com"}


def test_platform_links_bare_ids_become_records() -> None:
    links = platform_links_as_records({"platform_links": {"slack": "U1", "discord": {"id": "D1"}}})
    assert links["platform_links"] == {"slack": {"id": "U1"}, "discord": {"id": "D1"}}


def test_platform_link_times_parse() -> None:
    parsed = platform_link_times({"platform_links_connected_at": {"slack": "2026-01-02T03:04:05Z"}})
    assert parsed["platform_links_connected_at"] == {"slack": T0}


def test_onboarding_today_clears_what_todays_rules_refuse() -> None:
    document = {
        "onboarding": {
            "focus": "x",
            "pipeline_mode": "y",
            "phase": "retired_phase",
            "bio_status": "completed",
            "preferences": {
                "country": "IN",
                "custom_instructions": "be brief",
                "language": "de-DE",
                "other_need": "   ",
                "needs": ["retired_need"],
                "heard_from": "not_a_source",
            },
        }
    }
    onboarding = onboarding_today(document)["onboarding"]
    assert "focus" not in onboarding and "pipeline_mode" not in onboarding
    assert onboarding["phase"] is None
    assert onboarding["bio_status"] == "completed"
    assert onboarding["preferences"] == {
        "language": "de",
        "other_need": None,
        "needs": [],
        "heard_from": None,
    }


def test_global_instructions_carries_the_trimmed_text_at_revision_one() -> None:
    record = global_instructions(
        {
            "_id": OID,
            "created_at": T0,
            "onboarding": {"preferences": {"custom_instructions": " be brief "}},
        }
    )
    assert record["user_id"] == str(OID)
    assert (record["integration_id"], record["content"], record["revision"]) == (
        None,
        "be brief",
        1,
    )
    assert record["updated_at"] == T0


@pytest.mark.parametrize(("scope", "integration_id"), [("global", None), ("slack", "slack")])
def test_instructions_scope_becomes_its_integration(scope: str, integration_id: str | None) -> None:
    record = scope_as_integration({"user_id": "u", "scope": scope, "content": "x"})
    assert record == {"user_id": "u", "integration_id": integration_id, "content": "x"}


@pytest.mark.parametrize(("scope", "integration_id"), [("global", None), ("mcp:crm-1", "crm-1")])
def test_tool_shape_scope_becomes_its_integration(scope: str, integration_id: str | None) -> None:
    record = shape_scope_as_integration({"tool_name": "t", "scope": scope})
    assert record == {"tool_name": "t", "integration_id": integration_id}


def test_a_tool_shape_under_an_unknown_scope_is_quarantined() -> None:
    with pytest.raises(Quarantined):
        shape_scope_as_integration({"tool_name": "t", "scope": "user:abc"})


# ---- support requests ----


def test_a_support_request_stored_with_priority_tags_resolution_and_metadata_still_moves() -> None:
    spec = next(s for s in LEAF_SPECS if s.collection == "support_requests")
    stored = {
        "_id": "7c5b1a0e-0000-4000-8000-000000000001",
        "user_id": "6ac74a19fa5dfaf1f5770471",
        "ticket_id": "GAIA-20260101-ABCD1234",
        "user_email": "u@example.com",
        "type": "support",
        "title": "t",
        "description": "d",
        "status": "resolved",
        "priority": "medium",
        "tags": ["billing"],
        "resolved_at": T0,
        "metadata": {"source": "web_form", "user_agent": None},
        "created_at": T0,
        "updated_at": T0,
    }
    for normalise in spec.normalisers:
        stored = normalise(stored)

    assert not {"priority", "tags", "resolved_at", "metadata"} & stored.keys()
    assert spec.move(stored) is not None


# ---- subscriptions ----


def _stored_subscription(**extra: object) -> dict[str, object]:
    return {
        "_id": "6ac74a19fa5dfaf1f5770472",
        "dodo_subscription_id": "sub_1",
        "user_id": "6ac74a19fa5dfaf1f5770471",
        "status": "active",
        "created_at": T0,
        **extra,
    }


def _moved_subscription(stored: dict[str, object]) -> dict[str, object]:
    spec = next(s for s in LEAF_SPECS if s.collection == "subscriptions")
    for normalise in spec.normalisers:
        stored = normalise(stored)
    (row,) = spec.move(stored).rows["subscriptions"]
    return row


def test_a_subscription_stored_with_a_discount_keeps_it() -> None:
    assert _moved_subscription(_stored_subscription(discount_id="dis_launch"))["discount_id"] == (
        "dis_launch"
    )


def test_a_subscription_stored_without_a_discount_moves_with_none() -> None:
    assert _moved_subscription(_stored_subscription())["discount_id"] is None


# ---- todos ----


def test_todo_notify_flag_maps_to_delivery() -> None:
    assert todo_delivery_from_notify_flag({"notify_on_run": False}) == {"delivery": "silent"}
    assert todo_delivery_from_notify_flag({"notify_on_run": True}) == {"delivery": "now"}
    assert (
        todo_delivery_from_notify_flag({"notify_on_run": True, "inbox_desk": {}})["delivery"]
        == "brief"
    )
    assert todo_delivery_from_notify_flag({"notify_on_run": False, "delivery": "now"}) == {
        "delivery": "now"
    }


def test_asana_project_id_moves_to_gid_only_on_the_asana_trigger() -> None:
    assert asana_project_gid({"trigger_name": "asana_task_trigger", "project_id": "p"}) == {
        "trigger_name": "asana_task_trigger",
        "project_gid": "p",
    }
    kept = {"trigger_name": "asana_task_trigger", "project_id": "p", "project_gid": "g"}
    assert asana_project_gid(kept)["project_gid"] == "g"
    assert asana_project_gid({"trigger_name": "other", "project_id": "p"}) == {
        "trigger_name": "other",
        "project_id": "p",
    }
    watches = todo_watch_asana(
        {
            "trigger_subscriptions": [
                {"trigger_data": {"trigger_name": "asana_task_trigger", "project_id": "p"}}
            ]
        }
    )
    assert watches["trigger_subscriptions"][0]["trigger_data"]["project_gid"] == "p"


def test_todo_activity_starts_at_the_last_update() -> None:
    assert todo_activity_at({"updated_at": T0})["activity_at"] == T0
    assert todo_activity_at({"created_at": T0})["activity_at"] == T0


# ---- workflows, runs, playbooks, skills ----


def test_workflow_trigger_today() -> None:
    trigger = workflow_trigger_today(
        {
            "trigger_config": {
                "type": "schedule",
                "trigger_slug": "x",
                "next_run": "2026-01-02T03:04:05Z",
            }
        }
    )["trigger_config"]
    assert trigger == {"type": "schedule", "next_run": T0}


def test_workflow_schedule_copies_fold_into_the_trigger_which_wins() -> None:
    folded = workflow_schedule_in_trigger(
        {
            "repeat": "0 9 * * *",
            "scheduled_at": "2026-01-01T00:00:00Z",
            "trigger_config": {"type": "schedule", "cron_expression": "0 8 * * *"},
        }
    )
    assert folded == {
        "trigger_config": {
            "type": "schedule",
            "cron_expression": "0 8 * * *",
            "next_run": "2026-01-01T00:00:00Z",
        }
    }


def test_explore_templates_are_switched_off() -> None:
    assert explore_templates_inactive({"is_explore": True, "activated": True})["activated"] is False
    assert explore_templates_inactive({"activated": True})["activated"] is True


def test_a_retired_trigger_moves_to_its_successor_switched_off() -> None:
    moved = retired_trigger_to_successor({"activated": True, "trigger_config": {"type": "email"}})
    assert moved["activated"] is False
    assert moved["deactivated_reason"] == "trigger_retired"
    assert moved["trigger_config"]["type"] == "integration"
    assert moved["trigger_config"]["trigger_name"] == "gmail_new_message"
    off = retired_trigger_to_successor({"activated": False, "trigger_config": {"type": "calendar"}})
    assert "deactivated_reason" not in off


def test_workflow_delivery_prompt_and_steps() -> None:
    assert workflow_delivery_from_notify_flag({"notify_on_completion": False}) == {
        "delivery": "silent"
    }
    assert workflow_delivery_from_notify_flag({}) == {"delivery": "now"}
    assert workflow_prompt_from_description({"description": "d"})["prompt"] == "d"
    assert workflow_prompt_from_description({"prompt": "p", "description": "d"})["prompt"] == "p"
    steps = workflow_steps_today({"steps": [{"title": "t", "tool_name": "x", "order": 0}]})
    assert steps["steps"] == [{"title": "t"}]


def test_trace_without_subagent() -> None:
    assert trace_without_subagent({}) == {"trace": []}
    assert trace_without_subagent({"trace": [{"tool_name": "a", "subagent": "s"}]}) == {
        "trace": [{"tool_name": "a"}]
    }


REFUSED = {
    "status": "failed",
    "error_message": "429: {'error': 'rate_limit_exceeded', 'feature': 'trigger_workflow_executions'}",
}


def test_a_quota_refused_fire_is_dropped() -> None:
    with pytest.raises(Superseded):
        drop_refused_fire(REFUSED)


@pytest.mark.parametrize(
    "kept",
    [
        {**REFUSED, "conversation_id": "conv_1"},
        {**REFUSED, "trace": [{"tool_name": "a"}]},
        {**REFUSED, "status": "success"},
        {**REFUSED, "error_message": "429: {'feature': 'web_search'}"},
        {"status": "failed", "error_message": None},
    ],
    ids=["ran-in-a-chat", "made-calls", "succeeded", "another-feature", "no-error"],
)
def test_a_run_that_did_anything_is_kept(kept: dict[str, object]) -> None:
    assert drop_refused_fire(kept) == kept


def test_a_run_its_worker_left_running_is_closed_as_interrupted_when_it_began() -> None:
    started = datetime(2026, 12, 2, 17, 5, tzinfo=UTC)

    closed = close_dead_run({"status": "running", "started_at": started, "summary": None})

    assert closed == {
        "status": "failed",
        "started_at": started,
        "completed_at": started,
        "summary": None,
        "error_message": str(WorkflowFireInterrupted()),
        "end_reason": "interrupted",
    }


def test_a_closed_run_keeps_its_outcome() -> None:
    finished = {"status": "success", "error_message": None}

    assert close_dead_run(finished) == finished


STARTED = datetime(2026, 12, 2, 17, 5, tzinfo=UTC)
ENDED = datetime(2026, 12, 2, 17, 9, tzinfo=UTC)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (str(WorkflowFireInterrupted()), "interrupted"),
        (str(WorkflowFireTimedOut(1800)), "timed_out"),
        ("LLM provider returned 500", "agent_error"),
        (None, "agent_error"),
    ],
    ids=["interrupted", "timed-out", "unclassified", "no-error"],
)
def test_a_failed_runs_end_reason_comes_from_its_error(error: str | None, reason: str) -> None:
    failed = {
        "status": "failed",
        "started_at": STARTED,
        "completed_at": ENDED,
        "error_message": error,
    }

    assert run_end_reason(failed) == {**failed, "end_reason": reason}


def test_a_skipped_run_is_an_overlap_closed_when_it_began() -> None:
    skipped = {"status": "skipped", "started_at": STARTED, "completed_at": ENDED}

    assert run_end_reason(skipped) == {
        "status": "skipped",
        "started_at": STARTED,
        "completed_at": STARTED,
        "end_reason": "overlapped",
    }


def test_a_closed_run_without_its_time_is_closed_when_it_began() -> None:
    closed = run_end_reason({"status": "failed", "started_at": STARTED, "completed_at": None})

    assert closed["completed_at"] == STARTED


def test_a_successful_run_has_no_end_reason() -> None:
    succeeded = {"status": "success", "started_at": STARTED, "completed_at": ENDED}

    assert run_end_reason(succeeded) == succeeded


def test_a_runs_mode_is_system_then_replay_then_agent() -> None:
    run_mode = run_mode_from(replayed={"exec_replayed", "exec_both"}, system_workflows={"wf_brief"})

    def mode(execution_id: str, workflow_id: str) -> object:
        return run_mode({"execution_id": execution_id, "workflow_id": workflow_id})["run_mode"]

    assert mode("exec_both", "wf_brief") == "system"
    assert mode("exec_replayed", "wf_mail") == "replay"
    assert mode("exec_agent", "wf_mail") == "agent"


def test_a_disabled_integration_trigger_switches_the_workflow_off() -> None:
    disabled = {"activated": True, "trigger_config": {"type": "integration", "enabled": False}}
    assert disabled_integration_trigger_stays_off(disabled)["activated"] is False

    enabled = {"activated": True, "trigger_config": {"type": "integration", "enabled": True}}
    assert disabled_integration_trigger_stays_off(enabled) == enabled
    # Only the integration finders read enabled: a schedule ran on activated alone.
    schedule = {"activated": True, "trigger_config": {"type": "schedule", "enabled": False}}
    assert disabled_integration_trigger_stays_off(schedule) == schedule


def test_the_trigger_loses_its_enabled_flag() -> None:
    moved = workflow_trigger_today({"trigger_config": {"type": "manual", "enabled": True}})

    assert moved["trigger_config"] == {"type": "manual"}


def test_a_workflows_origin_is_named_where_its_fields_say() -> None:
    assert workflow_origin({"system_workflow_key": "gmail:triage"})["created_via"] == "system"
    assert workflow_origin({"source_todo_id": "t1"})["created_via"] == "todo_requested"
    assert workflow_origin({"title": "Mine"}) == {"title": "Mine"}


@pytest.mark.parametrize(
    ("fields", "worded_through"),
    [
        ({}, 0),
        ({"created_via": "chat_agent"}, 0),
        ({"created_via": "user_created"}, None),
        ({"source_todo_id": "t1"}, None),
        ({"created_via": "chat_agent", "system_workflow_key": "gmail:triage"}, None),
        ({"system_workflow_key": "gmail:triage"}, None),
        ({"is_explore": True}, None),
    ],
)
def test_the_row_of_a_workflow_says_who_worded_it(
    fields: dict[str, object], worded_through: int | None
) -> None:
    (spec,) = [spec for spec in AUTOMATION_SPECS if spec.name == "workflows"]
    document: dict[str, object] = {
        "_id": "wf_1",
        "user_id": "u1",
        "title": "Digest",
        "prompt": "p",
        "steps": [],
        "trigger_config": {"type": "manual"},
        "activated": False,
        "created_at": STARTED,
        **fields,
    }
    for normaliser in spec.normalisers:
        document = normaliser(document)
    # The row itself: a value the document leaves out would be written as NULL, the user's.
    (row,) = spec.move(document).rows["workflows"]
    assert row["worded_through_seq"] == worded_through
    assert row["titled_by_gaia"] is (worded_through == 0)


def test_a_completed_todo_without_its_time_takes_its_last_update() -> None:
    updated = datetime(2026, 3, 4, tzinfo=UTC)

    dated = todo_completion_in_step({"completed": True, "updated_at": updated})

    assert dated["completed_at"] == updated


def test_a_completed_todo_keeps_its_own_completion_time() -> None:
    done = {"completed": True, "completed_at": STARTED, "updated_at": ENDED}

    assert todo_completion_in_step(done) == done


def test_an_open_todo_loses_a_completion_time() -> None:
    reopened = todo_completion_in_step({"completed": False, "completed_at": STARTED})

    assert reopened == {"completed": False, "completed_at": None}


def test_each_users_later_inboxes_fold_into_their_oldest() -> None:
    early, late = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)
    inboxes = [
        {"_id": "b", "user_id": "u1", "created_at": late},
        {"_id": "a", "user_id": "u1", "created_at": early},
        {"_id": "c", "user_id": "u1", "created_at": late},
        {"_id": "d", "user_id": "u2", "created_at": late},
    ]

    assert surplus_inboxes(inboxes) == {"b": "a", "c": "a"}


def test_playbook_steps_strip_the_old_call_defaults_at_any_depth() -> None:
    document = {
        "steps": [
            {"tool": {"name": "a", "handoff": None, "steps": []}},
            {"for_each": {"steps": [{"tool": {"name": "b", "handoff": None, "steps": []}}]}},
            {"tool": {"name": "c", "handoff": "kept"}},
        ]
    }
    assert playbook_steps_today(document)["steps"] == [
        {"tool": {"name": "a"}},
        {"for_each": {"steps": [{"tool": {"name": "b"}}]}},
        {"tool": {"name": "c", "handoff": "kept"}},
    ]


def test_skill_updated_at_falls_back_to_installed_at() -> None:
    assert skill_updated_at({"installed_at": T0})["updated_at"] == T0


# ---- briefings and scouts ----


def test_briefing_state_rules() -> None:
    assert wind_down_cleared({"wind_down": {}}) == {"wind_down": None}
    assert wind_down_cleared({"wind_down": {"idle_days": 1}}) == {"wind_down": {"idle_days": 1}}
    with pytest.raises(Quarantined, match="schedule"):
        refuse_legacy_schedule({"schedule": {"frequency": "daily"}})


def test_scout_leftovers_drop_unless_the_watch_has_no_recipe() -> None:
    assert scout_watch_leftovers({"recipe_id": "r", "playbook": {}, "criteria": "c"}) == {
        "recipe_id": "r"
    }
    with pytest.raises(Quarantined, match="watch"):
        scout_watch_leftovers({"status": "watching", "playbook": {}})


# ---- integrations, files ----


def test_integration_refusals() -> None:
    with pytest.raises(Quarantined, match="slug"):
        refuse_public_without_slug({"is_public": True})
    assert refuse_public_without_slug({"is_public": True, "slug": "s"})
    with pytest.raises(Quarantined, match="connected_account_id"):
        refuse_legacy_connected_account({"connected_account_id": "c"})


def test_file_content_type_moves_to_type() -> None:
    assert file_type_from_content_type({"content_type": "image/png"}) == {"type": "image/png"}
    assert file_type_from_content_type({"content_type": "a", "type": "b"}) == {"type": "b"}


def test_a_usage_snapshot_stored_with_feature_titles_still_moves() -> None:
    """v0.9.0 self-host stored each feature's display title, which the model no longer keeps."""
    spec = next(s for s in LEAF_SPECS if s.collection == "usage_snapshots")
    feature = {
        "feature_key": "chat_messages",
        "feature_title": "Chat Messages",
        "period": "day",
        "used": 3,
        "limit": 0,
        "reset_time": T0,
        "updated_at": T0,
    }
    stored = {
        "_id": "6b18c54504c55127feaab735",
        "user_id": "6b18c54504c55127feaab731",
        "plan_type": "pro",
        "features": [feature, {**feature, "period": "month", "limit": 60000}],
        "snapshot_date": T0,
        "created_at": T0,
        "updated_at": T0,
    }
    for normalise in spec.normalisers:
        stored = normalise(stored)

    assert spec.move(stored) is not None


# ---- notifications and links ----


def test_metadata_becomes_details_by_its_key_set() -> None:
    todo = details_from_metadata({"todo_id": "t1"}, "todo")
    assert todo is not None
    assert todo["kind"] == "todo"
    assert details_from_metadata({"source": "memory_backfill"}, None) == {"kind": "memory_ready"}
    assert details_from_metadata({"nobody": "wrote this"}, None) is None
    assert details_from_metadata({}, None) is None


def test_notification_request_takes_the_rows_id_user_and_time() -> None:
    document = {
        "id": "n1",
        "user_id": "u1",
        "created_at": T0,
        "original_request": {
            "id": "stale",
            "user_id": "u1",
            "metadata": {"todo_id": "t1"},
            "source": "todo",
        },
    }
    request = notification_request_today(document)["original_request"]
    assert (request["id"], request["user_id"], request["created_at"]) == ("n1", "u1", T0)
    assert "metadata" not in request
    assert request["details"]["kind"] == "todo"


def test_a_notifications_unset_dead_fields_are_dropped_and_set_ones_quarantined() -> None:
    document = {
        "original_request": {"scheduled_for": None},
        "channels": [{"channel_type": "email", "retry_count": 0}],
    }
    assert "scheduled_for" not in notification_request_today(document)["original_request"]
    assert notification_channels_unique(document)["channels"] == [{"channel_type": "email"}]
    with pytest.raises(Quarantined):
        notification_request_today({"original_request": {"scheduled_for": T0}})
    with pytest.raises(Quarantined):
        notification_channels_unique({"channels": [{"channel_type": "email", "retry_count": 2}]})


def test_a_null_notification_status_is_derived() -> None:
    assert notification_status_derived({"status": None, "read_at": T0})["status"] == "read"
    delivered = {"status": None, "channels": [{"status": "delivered"}]}
    assert notification_status_derived(delivered)["status"] == "delivered"
    assert notification_status_derived({"status": None})["status"] == "failed"


def test_notification_channels_keep_the_last_per_type() -> None:
    document = {"channels": [{"channel_type": "email", "n": 1}, {"channel_type": "email", "n": 2}]}
    assert notification_channels_unique(document)["channels"] == [{"channel_type": "email", "n": 2}]


def test_snapshot_published_at_defaults_to_the_links_creation() -> None:
    assert (
        snapshot_published_at({"created_at": T0, "snapshot": {}})["snapshot"]["published_at"] == T0
    )


# ---- conversations ----


def test_conversation_created_at_is_the_instant_the_document_model_holds() -> None:
    assert conversation_created_at({"createdAt": "2026-01-02T03:04:05.000Z"})["createdAt"] == (
        datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    )


def test_a_normalised_conversation_created_at_parses_faithfully() -> None:
    stored = {
        "user_id": "6b1666b47d158717d2866ad2",
        "conversation_id": "c1",
        "description": "x",
        "source": "web",
        "createdAt": "2026-01-02T03:04:05.123Z",
    }
    parsed = parse(ConversationDocument, conversation_created_at(stored))
    assert parsed.createdAt == datetime(2026, 1, 2, 3, 4, 5, 123000, tzinfo=UTC)


def test_conversation_metadata_keeps_only_the_workflow_binding() -> None:
    kept = conversation_metadata(
        {"metadata": {"workflow_id": "w", "workflow_title": "t", "created_by": "x"}}
    )
    assert kept["metadata"] == {"workflow_id": "w"}
    with pytest.raises(Quarantined, match="unknown keys"):
        conversation_metadata({"metadata": {"surprise": 1}})


def test_an_unflushed_outbox_is_refused_and_empty_cards_are_dropped() -> None:
    with pytest.raises(Quarantined, match="outbox"):
        refuse_unflushed_outbox({"outbox": {"4": {}}})
    assert refuse_unflushed_outbox({"outbox": {}}) == {"outbox": {}}
    assert tool_data_empty_as_null({"tool_data": [], "text": "t"}) == {"text": "t"}


def test_an_ok_call_without_usage_is_the_no_usage_failure_it_was() -> None:
    empty = {"status": "ok", "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
    assert llm_call_without_usage_failed(empty) == {
        **empty,
        "status": "error",
        "error_family": "no_usage",
    }
    priced = {"status": "ok", "input_tokens": 3, "output_tokens": 0, "cost_usd": 0.0}
    assert llm_call_without_usage_failed(priced) == priced
    failed = {"status": "error", "error_family": "timeout"}
    assert llm_call_without_usage_failed(failed) == failed


def test_todo_watches_take_the_order_the_table_reads_them_in() -> None:
    later = {"id": "a", "created_at": T0.replace(hour=5)}
    earlier_b = {"id": "b", "created_at": T0}
    earlier_a = {"id": "a2", "created_at": T0}
    ordered = todo_watches_in_read_order({"trigger_subscriptions": [later, earlier_b, earlier_a]})
    assert [w["id"] for w in ordered["trigger_subscriptions"]] == ["a2", "b", "a"]


def test_notification_channels_take_channel_type_order() -> None:
    document = {"channels": [{"channel_type": "telegram"}, {"channel_type": "email"}]}
    assert [c["channel_type"] for c in notification_channels_unique(document)["channels"]] == [
        "email",
        "telegram",
    ]


def test_no_platform_links_is_none() -> None:
    assert platform_links_as_records({"platform_links": {}}) == {"platform_links": None}
    assert platform_link_times({"platform_links_connected_at": {}}) == {
        "platform_links_connected_at": None
    }


def test_a_user_whose_standing_permission_stored_granted_at_as_text_still_moves() -> None:
    """Regression: the app stored granted_at as ISO text, so the user and all their rows were quarantined."""
    spec = next(s for s in USER_SPECS if s.name == "users")
    stored: RawDocument = {
        "_id": ObjectId("6812f0b3c9a14e2b7d5a9b01"),
        "email": "a@b.com",
        "created_at": T0,
        "hil_preferences": {
            "standing_permissions": [
                {
                    "id": "p1",
                    "scope": "app",
                    "tool": "send",
                    "grant": "yes",
                    "granted_at": "2026-01-02T03:04:05.761260Z",
                }
            ]
        },
    }
    for normalise in spec.normalisers:
        stored = normalise(stored)

    (permission,) = spec.move(stored).rows["user_standing_permissions"]
    assert permission["granted_at"] == T0.replace(microsecond=761260)


def test_standing_permissions_load_after_the_todos_a_task_scoped_one_names() -> None:
    """Regression: a task-scoped permission loaded with its user, before todos, and refused its batch."""
    order = [spec.name for spec in load_order(SPECS)]
    users = next(s for s in USER_SPECS if s.name == "users")

    assert "user_standing_permissions" not in users.tables
    assert order.index("users.standing_permissions") > order.index("todos")


def _user_with_hil_and_nurture() -> UserDocument:
    return UserDocument.model_validate(
        {
            "id": "6812f0b3c9a14e2b7d5a9b01",
            "email": "a@b.com",
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "hil_preferences": {
                "mode": "auto",
                "never_auto_tools": ["wipe"],
                "tool_overrides": {"send": True},
                "standing_permissions": [
                    {"id": "p1", "scope": "app", "tool": "send", "grant": "yes"}
                ],
            },
            "nurture": {
                "completed_steps": ["welcome", "day_1"],
                "history": [
                    {"step": "welcome", "at": datetime(2026, 1, 2, tzinfo=UTC), "status": "sent"}
                ],
            },
        }
    )


def test_a_users_hil_overrides_permissions_and_nurture_become_rows() -> None:
    rows = user_children(_user_with_hil_and_nurture(), {"id": "6812f0b3c9a14e2b7d5a9b01"})

    assert rows["user_hil_tool_overrides"] == [
        {"user_id": "6812f0b3c9a14e2b7d5a9b01", "tool_name": "send", "ask": True}
    ]
    assert [p["id"] for p in rows["user_standing_permissions"]] == ["p1"]
    assert [(e["step"], e["status"]) for e in rows["user_nurture_events"]] == [
        ("welcome", "sent"),
        ("day_1", "skipped"),
    ]


def test_the_users_row_keeps_the_mode_and_drops_what_has_a_table() -> None:
    row = without_children(_user_with_hil_and_nurture())

    assert row.nurture is None
    assert row.hil_preferences is not None
    assert (row.hil_preferences.mode, row.hil_preferences.never_auto_tools) == ("auto", ["wipe"])
    assert row.hil_preferences.tool_overrides == {}
    assert row.hil_preferences.standing_permissions == []


def test_an_ownerless_call_names_no_run() -> None:
    call = {"user_id": None, "agent_name": "hil_tool_classification", "workflow_execution_id": "e1"}
    assert ownerless_call_names_no_run(call) == {
        "user_id": None,
        "agent_name": "hil_tool_classification",
        "conversation_id": None,
        "workflow_id": None,
        "workflow_execution_id": None,
    }


def test_a_users_call_keeps_its_runs() -> None:
    call = {"user_id": "u1", "conversation_id": "c1", "workflow_execution_id": "e1"}
    assert ownerless_call_names_no_run(call) == call


@pytest.mark.parametrize(
    ("source", "workflow_id", "todo_id"), [("workflow", "w1", None), ("todo", None, "w1")]
)
def test_a_held_item_is_keyed_by_the_column_its_kind_names(
    source: str, workflow_id: str | None, todo_id: str | None
) -> None:
    assert held_source_by_kind({"source": source, "source_id": "w1"}) == {
        "source": source,
        "workflow_id": workflow_id,
        "todo_id": todo_id,
    }


def test_a_playbook_keeps_the_run_that_wrote_it_and_a_recipe_names_none() -> None:
    assert playbook_authored_run({"authored_run": "stream-1"}) == {"authored_run_id": "stream-1"}
    assert playbook_authored_run({"authored_run": "recipe:calendar:meeting_reminder"}) == {
        "authored_run_id": None
    }
    assert playbook_authored_run({}) == {"authored_run_id": None}


class _Users:
    def __init__(self, users: list[RawDocument]) -> None:
        self.users = users

    def find(self, *_: object) -> Iterator[RawDocument]:
        return iter(self.users)


class _Source:
    def __init__(self, collections: Mapping[str, _Users]) -> None:
        self.collections = collections

    def __getitem__(self, name: str) -> _Users:
        return self.collections[name]


def _moved_conversation(document: RawDocument, holo_conversation_id: str) -> object:
    users = _Users([{"onboarding": {"holo_conversation_id": holo_conversation_id}}])
    prepared = prepare(CONVERSATION_SPEC, cast(Database[RawDocument], _Source({"users": users})))
    for normaliser in prepared.normalisers:
        document = normaliser(document)
    return CONVERSATION_SPEC.expect(document)[1]


def _seeded(conversation_id: str) -> RawDocument:
    return {
        "_id": OID,
        "conversation_id": conversation_id,
        "user_id": "694d0b9fbfd9a1b7237e7e90",
        "description": "Your holo card is ready",
        "source": "web",
        "is_system_generated": True,
        "createdAt": T0.isoformat(),
    }


def test_the_holo_card_conversation_moves_with_its_purpose() -> None:
    moved = cast(dict[str, dict[str, object]], _moved_conversation(_seeded("c-holo"), "c-holo"))

    head = moved["document"]
    assert (head["system_purpose"], head["is_system_generated"]) == ("holo_card", True)


def test_a_system_generated_conversation_with_no_purpose_is_named_not_moved() -> None:
    with pytest.raises(Quarantined, match="is_system_generated"):
        _moved_conversation(_seeded("c-other"), "c-holo")
