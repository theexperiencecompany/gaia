"""analytics.py: the drift guard between PostHog and the event catalog.

Every rule here names a way a dashboard reads zero without anyone noticing:

* a tile still queries a renamed event (`chat:message_sent` read 0 for seven
  weeks after the rename to `chat:message_submitted`);
* the event survived but the tile filters or breaks down on a property the
  event no longer carries;
* the reference hides inside HogQL, where no UI shows the event name;
* the project's test-account filter drops every event, so every filtered tile
  reads 0 while the unfiltered one does not;
* a canonical action drifts from its checked-in definition, or a rename ships
  without the action that stitches the old name to the new one.

The insights are real ones from the 2026-10-08 snapshot; the catalog is a
small hand-made one in the shape `mise analytics:types` exports.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import sys
from types import ModuleType
from typing import Any

from lib import nx_affected
import pytest
import yaml

CI = Path(__file__).resolve().parent.parent
SCRIPT = CI / "analytics.py"
INSIGHTS = json.loads((CI / "tests" / "fixtures" / "posthog_insights.json").read_text())["insights"]

CATALOG_DOC: dict[str, Any] = {
    # The generated shape: shared fields live once, in base_properties.
    "base_properties": {"Attribution": {"properties": {"actor": {}, "trigger": {}, "surface": {}}}},
    "events": [
        {
            "event": "chat:message_submitted",
            "budget_per_user_day": 200,
            "previous_names": ["chat:message_sent"],
            "base_properties": "Attribution",
            "properties": {"properties": {"source": {}, "has_files": {}, "platform": {}}},
        },
        {
            "event": "hil:decision_submitted",
            "budget_per_user_day": 50,
            "previous_names": [],
            "base_properties": "Attribution",
            "properties": {"properties": {"approval_id": {}, "card_age_seconds": {}}},
        },
        {
            "event": "rate_limit:hit",
            "budget_per_user_day": 100,
            "previous_names": ["rate_limit_hit"],
            "base_properties": "Attribution",
            "properties": {"properties": {"feature": {}, "plan": {}, "origin": {}}},
        },
        {
            "event": "onboarding:started",
            "budget_per_user_day": 10,
            "previous_names": [],
            "base_properties": "Attribution",
            "properties": {"properties": {}},
        },
        {
            "event": "onboarding:completed",
            "budget_per_user_day": 10,
            "previous_names": [],
            "base_properties": "Attribution",
            "properties": {"properties": {"platform": {}}},
        },
        {
            "event": "payment:checkout_started",
            "budget_per_user_day": 20,
            "previous_names": [],
            "base_properties": "Attribution",
            "properties": {"properties": {"source": {}}},
        },
        {
            "event": "subscription:activated",
            "budget_per_user_day": 2,
            "previous_names": [],
            "base_properties": "Attribution",
            "properties": {"properties": {"plan": {}}},
        },
        {
            "event": "user:signed_up",
            "budget_per_user_day": 1,
            "previous_names": [],
            "base_properties": "Attribution",
            "properties": {"properties": {"signup_method": {}}},
        },
    ],
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("analytics_cli", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


analytics = _load()


@pytest.fixture
def catalog() -> Any:
    return analytics.Catalog.from_doc(CATALOG_DOC)


def _insight(insight_id: int) -> dict[str, Any]:
    return next(i for i in INSIGHTS if i["id"] == insight_id)


def _bad(insight_id: int, catalog: Any) -> list[tuple[str, str, str | None]]:
    findings = analytics.bad_refs(_insight(insight_id)["query"], catalog, actions={})
    return sorted((f.kind, f.name, f.suggestion) for f in findings)


# ---------------------------------------------------------------------------
# (a) insights reference only catalog events and properties


def test_a_renamed_event_on_a_tile_points_at_its_successor(catalog: Any) -> None:
    assert _bad(6589947, catalog) == [("event", "chat:message_sent", "chat:message_submitted")]


def test_a_series_property_filter_is_checked_against_that_series_event(catalog: Any) -> None:
    assert _bad(11843360, catalog) == []
    query = json.loads(json.dumps(_insight(11843360)["query"]))
    query["source"]["series"][0]["properties"][0]["key"] = "approval_id"
    assert _bad_query(query, catalog) == [("property", "approval_id", None)]


def test_the_generated_catalog_gives_a_server_event_its_attribution() -> None:
    catalog = analytics.Catalog.load()
    assert {"actor", "trigger", "surface"} <= catalog.properties["chat:message_submitted"]


@pytest.mark.parametrize("shared", ["actor"])
def test_a_filter_on_a_shared_attribution_property_is_a_real_ref(catalog: Any, shared: str) -> None:
    """The generated catalog keeps attribution in base_properties, not on each event."""
    query = json.loads(json.dumps(_insight(11843360)["query"]))
    query["source"]["series"][0]["properties"][0]["key"] = shared
    assert _bad_query(query, catalog) == []


def _bad_query(query: dict[str, Any], catalog: Any) -> list[tuple[str, str, str | None]]:
    return sorted(
        (f.kind, f.name, f.suggestion) for f in analytics.bad_refs(query, catalog, actions={})
    )


def test_a_dead_event_does_not_also_flag_every_property_it_carried(catalog: Any) -> None:
    assert _bad(11845518, catalog) == [("event", "hil:approval_decided", "hil:decision_submitted")]


def test_retention_entities_are_events_too(catalog: Any) -> None:
    assert _bad(6589959, catalog) == [("event", "chat:message_sent", "chat:message_submitted")]


def test_a_hogql_breakdown_contributes_its_properties(catalog: Any) -> None:
    assert _bad(11845123, catalog) == []
    query = json.loads(json.dumps(_insight(11845123)["query"]))
    query["source"]["breakdownFilter"]["breakdowns"][0]["property"] = "properties.sources"
    assert _bad_query(query, catalog) == [("property", "sources", "source")]


def test_a_funnel_flags_each_dead_step_once(catalog: Any) -> None:
    assert _bad(6589753, catalog) == [
        ("event", "chat:first_message_sent", "chat:message_submitted"),
        ("event", "onboarding:step_completed", "onboarding:completed"),
    ]


def test_a_hogql_query_is_read_for_its_events_and_properties(catalog: Any) -> None:
    assert _bad(11403383, catalog) == [("event", "rate_limit_hit", "rate_limit:hit")]


def test_hogql_person_properties_and_sdk_names_are_not_catalog_refs(catalog: Any) -> None:
    # p is the persons alias, so p.properties.email is a person property; $ai_* is the SDK's.
    assert _bad(11403259, catalog) == []


def test_hogql_extraction_reads_comparisons_lists_and_aliases() -> None:
    ((events, props),) = analytics.hogql_scopes(
        "SELECT e.properties.source, properties['has_files'], person.properties.plan, "
        "'properties.inside_a_string' AS s FROM events AS e "
        "WHERE e.event IN ('a:one', 'b:two') OR 'c:three' = event OR event != 'd:four' "
        "-- event = 'e:commented_out'\n"
        "AND properties.event = 'not:an_event'"
    )
    assert events == {"a:one", "b:two", "c:three", "d:four"}
    assert props == {"source", "has_files", "event"}


def test_an_unknown_query_kind_fails_instead_of_passing_unread(catalog: Any) -> None:
    query = {"kind": "InsightVizNode", "source": {"kind": "SomeNewQuery", "series": []}}
    assert _bad_query(query, catalog) == [("kind", "SomeNewQuery", None)]


def test_an_action_series_scopes_properties_to_the_action_events(catalog: Any) -> None:
    query = {
        "kind": "InsightVizNode",
        "source": {
            "kind": "TrendsQuery",
            "series": [{"kind": "ActionsNode", "id": 7}],
            "breakdownFilter": {"breakdown": "has_files", "breakdown_type": "event"},
        },
    }
    actions = {7: {"chat:message_submitted"}}
    assert analytics.bad_refs(query, catalog, actions=actions) == []
    actions = {7: {"user:signed_up"}}
    assert [f.name for f in analytics.bad_refs(query, catalog, actions=actions)] == ["has_files"]


def test_a_property_an_sdk_event_in_the_same_query_may_carry_is_not_judged(catalog: Any) -> None:
    query = {
        "kind": "HogQLQuery",
        "query": "SELECT properties.agent_name FROM events "
        "WHERE event IN ('$ai_generation', 'rate_limit:hit')",
    }
    assert _bad_query(query, catalog) == []
    query["query"] = query["query"].replace("'$ai_generation', ", "")
    assert _bad_query(query, catalog) == [("property", "agent_name", None)]


def test_an_action_whose_step_is_no_catalog_event_is_a_bad_ref(catalog: Any) -> None:
    query = {"kind": "TrendsQuery", "series": [{"kind": "ActionsNode", "id": 7}]}
    stale = {7: {"hil:approval_decided"}}
    assert [
        (f.kind, f.name, f.suggestion) for f in analytics.bad_refs(query, catalog, actions=stale)
    ] == [("event", "hil:approval_decided", "hil:decision_submitted")]


def test_a_continuity_action_may_step_on_a_previous_name(catalog: Any) -> None:
    query = {"kind": "TrendsQuery", "series": [{"kind": "ActionsNode", "id": 7}]}
    continuity = {7: {"chat:message_sent", "chat:message_submitted"}}
    assert analytics.bad_refs(query, catalog, actions=continuity) == []


@pytest.mark.parametrize("action_id", [7, 7.0, "7"])
def test_an_action_id_reads_the_way_posthog_serves_it(catalog: Any, action_id: object) -> None:
    """Live retention insights serve action ids as floats (377394.0 broke the PR check)."""
    retention = {
        "kind": "RetentionQuery",
        "retentionFilter": {
            "targetEntity": {"type": "actions", "id": action_id},
            "returningEntity": {"type": "actions", "id": action_id},
        },
    }
    series = {"kind": "TrendsQuery", "series": [{"kind": "ActionsNode", "id": action_id}]}
    actions = {7: {"chat:message_submitted"}}
    assert analytics.bad_refs(retention, catalog, actions=actions) == []
    assert analytics.bad_refs(series, catalog, actions=actions) == []


@pytest.mark.parametrize("action_id", [7.5, True, "seven", None])
def test_an_action_id_that_is_no_id_fails_loudly(catalog: Any, action_id: object) -> None:
    series = {"kind": "TrendsQuery", "series": [{"kind": "ActionsNode", "id": action_id}]}
    with pytest.raises(analytics.JsonShapeError):
        analytics.bad_refs(series, catalog, actions={})


def test_an_action_that_no_longer_exists_is_a_bad_ref(catalog: Any) -> None:
    query = {"kind": "TrendsQuery", "series": [{"kind": "ActionsNode", "id": 99}]}
    assert _bad_query(query, catalog) == [("action", "99", None)]


class _Project:
    """The three reads the insight check makes, answering from memory instead of the API."""

    def __init__(self, insights: list[dict[str, Any]]) -> None:
        self._insights = insights

    def dashboards(self) -> list[dict[str, Any]]:
        return [{"id": 1, "name": "Chat & Engagement"}]

    def actions(self) -> list[dict[str, Any]]:
        return []

    def insights(self) -> list[dict[str, Any]]:
        return self._insights


def test_only_insights_on_a_live_dashboard_are_read_and_the_rest_are_counted(
    catalog: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    dead = _insight(6589947)
    project = _Project(
        [
            {**dead, "dashboards": [1]},
            {**dead, "id": 2, "dashboards": [1188161]},  # a soft-deleted dashboard
            {**dead, "id": 3, "dashboards": []},
        ]
    )
    failures = analytics._insight_failures(project, catalog)
    assert failures == [
        'Chat & Engagement › "Daily messages sent" (insight 6589947) › '
        "event chat:message_sent — not in the catalog (renamed to chat:message_submitted)"
    ]
    assert "2 saved insights on no live dashboard not read" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# (b) the live project settings equal config/posthog/project.json


SETTINGS = {
    "test_account_filters": [{"key": "NOT ifNull(x, false)", "type": "hogql"}],
    "test_account_filters_default_checked": True,
    "primary_dashboard": 1,
}


def test_identical_settings_have_no_diff() -> None:
    live = {**SETTINGS, "name": "GAIA", "timezone": "Asia/Kolkata"}
    assert analytics.settings_diff(SETTINGS, live) == []


def test_a_changed_filter_names_the_setting_and_both_values() -> None:
    live = {**SETTINGS, "test_account_filters": [{"key": "x", "type": "hogql"}]}
    (diff,) = analytics.settings_diff(SETTINGS, live)
    assert "test_account_filters" in diff
    assert "NOT ifNull(x, false)" in diff and '"x"' in diff


def test_a_setting_missing_from_the_live_project_is_a_diff() -> None:
    live = {k: v for k, v in SETTINGS.items() if k != "primary_dashboard"}
    assert [d.split(":")[0] for d in analytics.settings_diff(SETTINGS, live)] == [
        "primary_dashboard"
    ]


# ---------------------------------------------------------------------------
# (c) the test-account filter does not drop every event


def test_the_probe_fails_when_the_filter_drops_every_signup() -> None:
    assert analytics.probe_failure(filtered=0, unfiltered=49) is not None


@pytest.mark.parametrize(("filtered", "unfiltered"), [(48, 49), (0, 0)])
def test_the_probe_passes_otherwise(filtered: int, unfiltered: int) -> None:
    assert analytics.probe_failure(filtered=filtered, unfiltered=unfiltered) is None


class _CachingQueryApi:
    """The /query/ endpoint as PostHog serves it: a repeated query returns the cached rows unless refreshed."""

    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.cache: dict[str, dict[str, Any]] = {}

    def request(
        self, method: str, path: str, body: Any = None, *, idempotent: bool | None = None
    ) -> dict[str, Any]:
        key = json.dumps(body["query"], sort_keys=True)
        if body.get("refresh") != "force_blocking" and key in self.cache:
            return self.cache[key]
        self.cache[key] = {"results": list(self.rows)}
        return self.cache[key]


def test_a_hogql_read_after_a_write_sees_the_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: a cached read listed 5 just-merged persons as unmerged, so a re-run would merge them again."""
    client = analytics.PostHog("https://us.posthog.com", 1, "phx_test")
    api = _CachingQueryApi([["a@x.io", "person-1"]])
    monkeypatch.setattr(client, "_request", api.request)

    assert client.hogql("SELECT 1") == [["a@x.io", "person-1"]]
    api.rows = [["a@x.io", "person-2"]]

    assert client.hogql("SELECT 1") == [["a@x.io", "person-2"]]


@pytest.mark.parametrize("filter_test_accounts", [True])
def test_the_probe_asks_a_trends_query_the_way_a_tile_does(
    monkeypatch: pytest.MonkeyPatch, filter_test_accounts: bool
) -> None:
    """A HogQL {filters} placeholder next to values is rejected live: "Global variable not found: filters"."""
    client = analytics.PostHog("https://us.posthog.com", 1, "phx_test")
    sent: list[tuple[str, str, Any]] = []

    def request(
        method: str, path: str, body: Any = None, *, idempotent: bool | None = None
    ) -> dict[str, Any]:
        sent.append((method, path, body))
        return {"results": [{"count": 54.0, "data": [10, 44]}]}

    monkeypatch.setattr(client, "_request", request)

    assert client.probe(filter_test_accounts=filter_test_accounts) == 54
    assert sent == [
        (
            "POST",
            "/api/projects/1/query/",
            {
                "query": {
                    "kind": "TrendsQuery",
                    "series": [{"kind": "EventsNode", "event": "user:signed_up", "math": "total"}],
                    "dateRange": {"date_from": "-7d"},
                    "filterTestAccounts": filter_test_accounts,
                },
                "refresh": "force_blocking",
            },
        )
    ]


# ---------------------------------------------------------------------------
# (d) canonical actions: live equals the file, and renames are covered


def _live_action(
    name: str, steps: list[dict[str, Any]], tags: list[str] | None = None
) -> dict[str, Any]:
    # The shape GET /actions returns: every selector key present, nulls included.
    full_steps = [
        {
            "event": None,
            "properties": None,
            "selector": None,
            "selector_regex": None,
            "tag_name": None,
            "text": None,
            "text_matching": None,
            "href": None,
            "href_matching": None,
            "url": None,
            "url_matching": "contains",
            **step,
        }
        for step in steps
    ]
    return {
        "id": 1,
        "name": name,
        "description": "d",
        "tags": ["canonical"] if tags is None else tags,
        "steps": full_steps,
    }


BOUNDED = [{"key": "timestamp < toDateTime('2026-08-17 11:25:02.541', 'UTC')", "type": "hogql"}]
EXPECTED: list[dict[str, Any]] = [
    {
        "name": "Chat message submitted (continuous)",
        "description": "d",
        "tags": ["canonical"],
        "steps": [
            {"event": "chat:message_sent", "properties": BOUNDED},
            {"event": "chat:message_submitted"},
        ],
    }
]


def test_a_live_action_equal_to_the_file_has_no_diff() -> None:
    live_bounded = [{**BOUNDED[0], "value": None}]
    live = [
        _live_action(
            "Chat message submitted (continuous)",
            [
                {"event": "chat:message_sent", "properties": live_bounded},
                {"event": "chat:message_submitted"},
            ],
        ),
        _live_action("hi", [{"event": "$autocapture"}], tags=[]),
    ]
    assert analytics.action_diff(EXPECTED, live, tag="canonical") == []


def test_missing_changed_and_unlisted_canonical_actions_are_each_reported() -> None:
    changed = _live_action(
        "Chat message submitted (continuous)", [{"event": "chat:message_submitted"}]
    )
    unlisted = _live_action("Someone's action", [{"event": "user:signed_up"}])
    assert analytics.action_diff(EXPECTED, [], tag="canonical") == [
        "Chat message submitted (continuous): missing from the project"
    ]
    diffs = analytics.action_diff(EXPECTED, [changed, unlisted], tag="canonical")
    assert diffs[0].startswith("Chat message submitted (continuous): steps differ")
    assert (
        diffs[1]
        == "Someone's action: tagged canonical in the project but not in config/posthog/actions.json"
    )


def test_every_previous_name_must_be_stitched_to_its_successor(catalog: Any) -> None:
    assert analytics.coverage_gaps(catalog, EXPECTED) == [
        "rate_limit_hit -> rate_limit:hit: no canonical action has both as steps"
    ]


def test_an_action_with_only_the_old_name_does_not_stitch_the_rename(catalog: Any) -> None:
    old_only = [{**EXPECTED[0], "steps": EXPECTED[0]["steps"][:1]}]
    gaps = analytics.coverage_gaps(catalog, old_only)
    assert (
        "chat:message_sent -> chat:message_submitted: no canonical action has both as steps" in gaps
    )


def test_an_action_step_must_name_a_catalog_event_or_a_previous_name(catalog: Any) -> None:
    stale = [
        {**EXPECTED[0], "steps": [*EXPECTED[0]["steps"], {"event": "chat:first_message_sent"}]}
    ]
    gaps = analytics.coverage_gaps(catalog, stale)
    assert (
        "Chat message submitted (continuous): step chat:first_message_sent is not a catalog event or a previous name"
        in gaps
    )


class _ActionsProject:
    """The action reads and writes sync-actions makes, recorded instead of sent."""

    def __init__(self, live: list[dict[str, Any]], fail_updates: bool = False) -> None:
        self.live = live
        self.fail_updates = fail_updates
        self.writes: list[tuple[str, int | None, dict[str, Any]]] = []

    def actions(self) -> list[dict[str, Any]]:
        return self.live

    def create_action(self, action: dict[str, Any]) -> None:
        self.writes.append(("create", None, action))

    def update_action(self, action_id: int, action: dict[str, Any]) -> None:
        if self.fail_updates:
            raise analytics.PostHogError(f"PATCH actions/{action_id}/: HTTP 500")
        self.writes.append(("update", action_id, action))


NEW_ACTION = {
    "name": "Signed up",
    "description": "d",
    "tags": ["canonical"],
    "steps": [{"event": "user:signed_up"}],
}


def _sync(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    project: _ActionsProject,
    expected: list[dict[str, Any]],
    args: list[str],
) -> tuple[int, list[tuple[str, ...]]]:
    actions_json = tmp_path / "actions.json"
    actions_json.write_text(json.dumps({"tag": "canonical", "actions": expected}))
    monkeypatch.setattr(analytics, "ACTIONS_JSON", actions_json)
    scopes_asked: list[tuple[str, ...]] = []

    def client(scopes: tuple[str, ...]) -> _ActionsProject:
        scopes_asked.append(tuple(scopes))
        return project

    monkeypatch.setattr(analytics, "client_from_env", client)
    return analytics.main(["sync-actions", *args]), scopes_asked


def _stale_live() -> list[dict[str, Any]]:
    stale = _live_action(
        "Chat message submitted (continuous)", [{"event": "chat:message_submitted"}]
    )
    stale["id"] = 42
    return [stale]


def test_a_sync_dry_run_writes_nothing_and_asks_only_to_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _ActionsProject(_stale_live())
    code, scopes = _sync(monkeypatch, tmp_path, project, [*EXPECTED, NEW_ACTION], [])
    assert code == 0
    assert project.writes == []
    assert scopes == [tuple(analytics.READ_SCOPES)]
    assert capsys.readouterr().out.splitlines() == [
        "update  Chat message submitted (continuous) (action 42)",
        "create  Signed up",
        "2 change(s) planned (dry run; re-run with --apply to perform)",
    ]


def test_sync_apply_creates_the_missing_and_overwrites_the_changed_action(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project = _ActionsProject(_stale_live())
    code, scopes = _sync(monkeypatch, tmp_path, project, [*EXPECTED, NEW_ACTION], ["--apply"])
    assert code == 0
    assert scopes == [(*analytics.READ_SCOPES, analytics.WRITE_SCOPE)]
    assert project.writes == [
        ("update", 42, EXPECTED[0]),
        ("create", None, NEW_ACTION),
    ]


def test_sync_apply_leaves_an_action_equal_to_the_file_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live_bounded = [{**BOUNDED[0], "value": None}]
    same = _live_action(
        "Chat message submitted (continuous)",
        [
            {"event": "chat:message_sent", "properties": live_bounded},
            {"event": "chat:message_submitted"},
        ],
    )
    project = _ActionsProject([same])
    code, _ = _sync(monkeypatch, tmp_path, project, EXPECTED, ["--apply"])
    assert code == 0
    assert project.writes == []
    assert capsys.readouterr().out.splitlines() == ["0 change(s) applied"]


def test_a_failed_write_stops_the_sync(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    project = _ActionsProject(_stale_live(), fail_updates=True)
    with pytest.raises(analytics.PostHogError, match="PATCH actions/42/: HTTP 500"):
        _sync(monkeypatch, tmp_path, project, [*EXPECTED, NEW_ACTION], ["--apply"])
    assert project.writes == []


# ---------------------------------------------------------------------------
# (e) the loop alert is generated from the catalog's budgets


LOOP_SPEC: dict[str, Any] = json.loads(analytics.LOOP_ALERT_JSON.read_text())
_BUDGET_MAP = re.compile(r"transform\(event, \[([^\]]*)\], \[([^\]]*)\], (\d+)\)")


def _budgets_in(query: dict[str, Any]) -> tuple[dict[str, int], int]:
    """Read back the per-event budgets and the fallback the generated HogQL divides by."""
    match = _BUDGET_MAP.search(query["source"]["query"])
    assert match, query["source"]["query"]
    names = re.findall(r"'([^']*)'", match.group(1))
    budgets = [int(b) for b in match.group(2).split(",")]
    return dict(zip(names, budgets, strict=True)), int(match.group(3))


def _with_budget(event: str, budget: int) -> Any:
    doc = json.loads(json.dumps(CATALOG_DOC))
    next(e for e in doc["events"] if e["event"] == event)["budget_per_user_day"] = budget
    return analytics.Catalog.from_doc(doc)


def _live_loop(catalog: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the live insight and alert as GET returns them, matching what the catalog generates."""
    insight = {"id": LOOP_SPEC["insight"]["id"], **analytics.loop_insight(catalog, LOOP_SPEC)}
    want = analytics.loop_alert(LOOP_SPEC)
    alert = {
        "id": LOOP_SPEC["alert"]["id"],
        "name": want["name"],
        "insight": {"id": LOOP_SPEC["insight"]["id"], "name": insight["name"]},
        "threshold": {"id": "t-1", "name": "", **want["threshold"]},
        "config": dict(want["config"]),
        "state": "Firing",
    }
    return insight, alert


def test_the_loop_query_divides_each_event_by_its_own_catalog_budget(catalog: Any) -> None:
    budgets, fallback = _budgets_in(analytics.loop_insight(catalog, LOOP_SPEC)["query"])
    assert budgets == {e["event"]: e["budget_per_user_day"] for e in CATALOG_DOC["events"]}
    assert fallback == LOOP_SPEC["uncatalogued_budget_per_user_day"]


def test_the_loop_query_skips_ai_traces_and_test_accounts_and_names_the_alert_columns(
    catalog: Any,
) -> None:
    query = analytics.loop_insight(catalog, LOOP_SPEC)["query"]
    hogql = query["source"]["query"]
    assert "NOT startsWith(event, '$ai_')" in hogql
    assert query["source"]["filters"] == {"filterTestAccounts": True}
    config = analytics.loop_alert(LOOP_SPEC)["config"]
    assert f"AS {config['column']}" in hogql
    assert f"AS {config['label_column']}" in hogql


def test_the_loop_insight_description_fits_posthogs_limit() -> None:
    """Regression: a 428-character description made the first real sync-loop-alert --apply 400."""
    assert len(LOOP_SPEC["insight"]["description"]) <= analytics.POSTHOG_INSIGHT_DESCRIPTION_MAX


def test_a_live_loop_alert_equal_to_the_catalog_has_no_diff(catalog: Any) -> None:
    insight, alert = _live_loop(catalog)
    assert analytics.loop_alert_diff(catalog, LOOP_SPEC, insight, alert) == []


def test_a_budget_change_without_a_sync_fails_the_check(catalog: Any) -> None:
    insight, alert = _live_loop(_with_budget("chat:message_submitted", 300))
    (diff,) = analytics.loop_alert_diff(catalog, LOOP_SPEC, insight, alert)
    assert f"insight {LOOP_SPEC['insight']['id']}" in diff and "query" in diff


def test_the_flat_500_threshold_on_the_raw_count_fails_the_check(catalog: Any) -> None:
    insight, alert = _live_loop(catalog)
    alert["threshold"]["configuration"] = {"type": "absolute", "bounds": {"upper": 500}}
    alert["config"]["column"] = "events"
    diffs = analytics.loop_alert_diff(catalog, LOOP_SPEC, insight, alert)
    assert len(diffs) == 2
    assert any("threshold" in d and "500" in d for d in diffs)
    assert any("config" in d and '"events"' in d for d in diffs)


def test_an_alert_moved_to_another_insight_fails_the_check(catalog: Any) -> None:
    insight, alert = _live_loop(catalog)
    alert["insight"] = {"id": 1}
    (diff,) = analytics.loop_alert_diff(catalog, LOOP_SPEC, insight, alert)
    assert "insight" in diff and "1" in diff


class _LoopProject:
    """The loop insight and alert reads and writes, recorded instead of sent."""

    def __init__(self, insight: dict[str, Any], alert: dict[str, Any]) -> None:
        self.insight_doc, self.alert_doc = insight, alert
        self.writes: list[tuple[str, int | str, dict[str, Any]]] = []

    def insight(self, insight_id: int) -> dict[str, Any]:
        assert insight_id == self.insight_doc["id"]
        return self.insight_doc

    def alert(self, alert_id: str) -> dict[str, Any]:
        assert alert_id == self.alert_doc["id"]
        return self.alert_doc

    def update_insight(self, insight_id: int, body: dict[str, Any]) -> None:
        self.writes.append(("insight", insight_id, body))

    def update_alert(self, alert_id: str, body: dict[str, Any]) -> None:
        self.writes.append(("alert", alert_id, body))


def _sync_loop(
    monkeypatch: pytest.MonkeyPatch, project: _LoopProject, args: list[str]
) -> tuple[int, list[tuple[str, ...]]]:
    monkeypatch.setattr(
        analytics.Catalog, "load", classmethod(lambda cls: cls.from_doc(CATALOG_DOC))
    )
    scopes_asked: list[tuple[str, ...]] = []

    def client(scopes: tuple[str, ...]) -> _LoopProject:
        scopes_asked.append(tuple(scopes))
        return project

    monkeypatch.setattr(analytics, "client_from_env", client)
    return analytics.main(["sync-loop-alert", *args]), scopes_asked


def _stale_loop(catalog: Any) -> _LoopProject:
    insight, alert = _live_loop(_with_budget("chat:message_submitted", 300))
    alert["threshold"]["configuration"] = {"type": "absolute", "bounds": {"upper": 500}}
    return _LoopProject(insight, alert)


def test_a_loop_sync_dry_run_writes_nothing_and_asks_only_to_read(
    monkeypatch: pytest.MonkeyPatch, catalog: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _stale_loop(catalog)
    code, scopes = _sync_loop(monkeypatch, project, [])
    assert code == 0
    assert project.writes == []
    assert scopes == [tuple(analytics.READ_SCOPES)]
    assert capsys.readouterr().out.splitlines() == [
        f"update  insight {LOOP_SPEC['insight']['id']}: query",
        f"update  alert {LOOP_SPEC['alert']['id']}: threshold",
        "2 change(s) planned (dry run; re-run with --apply to perform)",
    ]


def test_loop_sync_apply_writes_the_generated_query_and_threshold(
    monkeypatch: pytest.MonkeyPatch, catalog: Any
) -> None:
    project = _stale_loop(catalog)
    code, scopes = _sync_loop(monkeypatch, project, ["--apply"])
    assert code == 0
    assert scopes == [(*analytics.READ_SCOPES, *analytics.LOOP_WRITE_SCOPES)]
    assert project.writes == [
        ("insight", LOOP_SPEC["insight"]["id"], analytics.loop_insight(catalog, LOOP_SPEC)),
        ("alert", LOOP_SPEC["alert"]["id"], analytics.loop_alert(LOOP_SPEC)),
    ]


def test_loop_sync_leaves_a_matching_insight_and_alert_alone(
    monkeypatch: pytest.MonkeyPatch, catalog: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _LoopProject(*_live_loop(catalog))
    code, _ = _sync_loop(monkeypatch, project, ["--apply"])
    assert code == 0
    assert project.writes == []
    assert capsys.readouterr().out.splitlines() == ["0 change(s) applied"]


# ---------------------------------------------------------------------------
# the key


def test_check_without_a_key_fails_loudly_and_names_what_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("POSTHOG_PERSONAL_API_KEY", raising=False)
    assert analytics.main(["check"]) != 0
    err = capsys.readouterr().err
    assert "POSTHOG_PERSONAL_API_KEY" in err
    for scope in ("insight:read", "project:read", "query:read", "dashboard:read", "action:read"):
        assert scope in err


def test_with_a_key_the_client_targets_the_checked_in_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("POSTHOG_PERSONAL_API_KEY", "phx_test")
    client = analytics.client_from_env(analytics.READ_SCOPES)
    project = json.loads(analytics.PROJECT_JSON.read_text())
    assert client is not None
    assert (client.netloc, client.base, client.key) == (
        project["host"].removeprefix("https://"),
        f"/api/projects/{project['project_id']}",
        "phx_test",
    )


def test_an_unknown_subcommand_is_a_usage_error() -> None:
    assert analytics.main(["nope"]) == 2


# ---------------------------------------------------------------------------
# the lane


WORKFLOW = CI.parent.parent / ".github" / "workflows" / "ci.yml"


@pytest.mark.parametrize(
    ("path", "runs"),
    [
        ("libs/shared/py/analytics/catalog/chat.py", True),
        ("libs/shared/py/analytics/client.py", False),
    ],
)
def test_the_check_runs_on_the_files_that_define_the_contract(path: str, runs: bool) -> None:
    assert ("ci:analytics-check" in nx_affected.select(["--files", path]).tasks) is runs


def test_the_ci_check_syncs_on_master_and_checks_the_rest_against_master() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    steps = workflow["jobs"]["lint-mixed"]["steps"]
    sync, check = [s for s in steps if "analytics.py" in str(s.get("run", ""))]
    secret = "${{ secrets.POSTHOG_PERSONAL_API_KEY }}"
    assert check["run"].startswith("python3 scripts/ci/analytics.py check ")
    assert "--live-catalog" in check["run"] and "--live-actions" in check["run"]
    # Everything but a master push is held to what master synced the project to.
    assert "env.CI_EVENT != 'push'" in check["env"]["LIVE"]
    assert check["env"]["POSTHOG_PERSONAL_API_KEY"] == secret
    assert sync["run"].splitlines() == [
        "python3 scripts/ci/analytics.py sync-actions --apply",
        "python3 scripts/ci/analytics.py sync-loop-alert --apply",
        "python3 scripts/ci/analytics.py sync-dashboards --apply",
    ]
    assert "--live-dashboards" in check["run"]
    assert "'ci:analytics-sync'" in sync["if"]
    assert sync["env"]["POSTHOG_PERSONAL_API_KEY"] == secret
    assert "'ci:analytics-check'" in check["if"]
    # Only a master push syncs, and the sync runs on what the check reads.
    known = nx_affected.checks()
    synced, checked = known["ci:analytics-sync"], known["ci:analytics-check"]
    assert (synced.events, synced.branch) == (("push",), "master")
    assert not synced.runs_on("pull_request", "master") and synced.runs_on("push", "master")
    assert nx_affected.select(["--files", "config/posthog/actions.json"]).tasks.keys() >= {
        synced.task,
        checked.task,
    }
    # Dependabot runs get no repo secrets: the check skips rather than failing.
    assert "dependabot[bot]" in check["if"]


class _CheckedProject(_LoopProject):
    """The rest of the reads check makes, answered so only the loop check can fail."""

    def project(self) -> dict[str, Any]:
        return {}

    def probe(self, filter_test_accounts: bool) -> int:
        return 1

    def actions(self) -> list[dict[str, Any]]:
        return []

    def dashboards(self) -> list[dict[str, Any]]:
        return []

    def insights(self) -> list[dict[str, Any]]:
        return []


# Each check test holds the others clean, so only the one under test can fail.
_DASHBOARD_CHECKS = ("dashboard_diff", "dashboard_ref_failures")


@pytest.mark.parametrize(("held_to_live", "code"), [(True, 0), (False, 1)])
def test_the_loop_alert_is_held_to_the_catalog_passed_as_live(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, held_to_live: bool, code: int
) -> None:
    """A PR's new events must not fail it while the live alert still matches master's catalog."""
    live_doc = json.loads(json.dumps(CATALOG_DOC))
    next(e for e in live_doc["events"] if e["event"] == "chat:message_submitted")[
        "budget_per_user_day"
    ] = 300
    live_catalog = tmp_path / "live-catalog.json"
    live_catalog.write_text(json.dumps(live_doc))
    monkeypatch.setattr(analytics, "CATALOG_JSON", tmp_path / "branch-catalog.json")
    (tmp_path / "branch-catalog.json").write_text(json.dumps(CATALOG_DOC))
    project = _CheckedProject(*_live_loop(analytics.Catalog.from_doc(live_doc)))
    monkeypatch.setattr(analytics, "client_from_env", lambda scopes: project)
    for clean in (
        "_insight_failures",
        "settings_diff",
        "action_diff",
        "coverage_gaps",
        *_DASHBOARD_CHECKS,
    ):
        monkeypatch.setattr(analytics, clean, lambda *a: [])

    args = ["--live-catalog", str(live_catalog)] if held_to_live else []
    assert analytics.main(["check", *args]) == code


@pytest.mark.parametrize(("held_to_live", "code"), [(True, 0), (False, 1)])
def test_the_actions_are_held_to_the_files_passed_as_live(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, held_to_live: bool, code: int
) -> None:
    """A PR that adds or renames a canonical action passes while live still matches master's file.

    The project can only be synced to the PR's actions.json once it merges, so
    checking the PR's copy failed every such PR (4 of 72 failures, 2026-10-23).
    """
    added = {
        "name": "Instructions updated (continuous)",
        "description": "d",
        "tags": ["canonical"],
        "steps": [{"event": "chat:message_submitted"}],
    }
    branch_actions = tmp_path / "branch-actions.json"
    branch_actions.write_text(json.dumps({"tag": "canonical", "actions": [*EXPECTED, added]}))
    live_actions = tmp_path / "live-actions.json"
    live_actions.write_text(json.dumps({"tag": "canonical", "actions": EXPECTED}))
    monkeypatch.setattr(analytics, "ACTIONS_JSON", branch_actions)
    # Only the rename EXPECTED stitches, so the rename coverage is clean too.
    doc = json.loads(json.dumps(CATALOG_DOC))
    for event in doc["events"]:
        if event["event"] != "chat:message_submitted":
            event["previous_names"] = []
    monkeypatch.setattr(analytics, "CATALOG_JSON", tmp_path / "catalog.json")
    (tmp_path / "catalog.json").write_text(json.dumps(doc))

    class _Live(_CheckedProject):
        def actions(self) -> list[dict[str, Any]]:
            return [_live_action(a["name"], a["steps"]) for a in EXPECTED]

    project = _Live(*_live_loop(analytics.Catalog.from_doc(CATALOG_DOC)))
    monkeypatch.setattr(analytics, "client_from_env", lambda scopes: project)
    for clean in ("_insight_failures", "settings_diff", "loop_alert_diff", *_DASHBOARD_CHECKS):
        monkeypatch.setattr(analytics, clean, lambda *a: [])

    args = ["--live-actions", str(live_actions)] if held_to_live else []
    assert analytics.main(["check", *args]) == code


@pytest.mark.parametrize(("stitched_in", "code"), [("branch", 0), ("master", 1)])
def test_a_rename_is_held_to_the_branchs_own_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stitched_in: str, code: int
) -> None:
    """The PR that forgets a rename fails, and the one that adds the missing action passes.

    Held to master's files, #2769 merged with a rename no action covered, and every PR
    after it failed, the fix included.
    """
    doc = json.loads(json.dumps(CATALOG_DOC))
    for event in doc["events"]:
        if event["event"] != "chat:message_submitted":
            event["previous_names"] = []
    paths = {name: tmp_path / f"{name}.json" for name in ("branch", "master", "catalog")}
    paths["catalog"].write_text(json.dumps(doc))
    for name in ("branch", "master"):
        actions = EXPECTED if name == stitched_in else []
        paths[name].write_text(json.dumps({"tag": "canonical", "actions": actions}))
    monkeypatch.setattr(analytics, "CATALOG_JSON", paths["catalog"])
    monkeypatch.setattr(analytics, "ACTIONS_JSON", paths["branch"])
    project = _CheckedProject(*_live_loop(analytics.Catalog.from_doc(CATALOG_DOC)))
    monkeypatch.setattr(analytics, "client_from_env", lambda scopes: project)
    for clean in (
        "_insight_failures",
        "settings_diff",
        "action_diff",
        "loop_alert_diff",
        *_DASHBOARD_CHECKS,
    ):
        monkeypatch.setattr(analytics, clean, lambda *a: [])

    held_to_master = ["--live-catalog", paths["catalog"], "--live-actions", paths["master"]]
    assert analytics.main(["check", *map(str, held_to_master)]) == code


class _FlakyTransport:
    """Stands in for PostHog._send: each call pops the next scripted outcome."""

    def __init__(self, outcomes: list[tuple[int, str] | Exception]) -> None:
        self.outcomes = outcomes
        self.calls: list[str] = []

    def __call__(self, method: str, path: str, body: Any) -> tuple[int, str]:
        self.calls.append(method)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _client_over(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[tuple[int, str] | Exception]
) -> tuple[Any, _FlakyTransport]:
    client = analytics.PostHog("https://us.posthog.com", 1, "phx_test")
    transport = _FlakyTransport(outcomes)
    monkeypatch.setattr(client, "_send", transport)
    monkeypatch.setattr(analytics.time, "sleep", lambda _s: None)
    return client, transport


@pytest.mark.parametrize(
    "flake",
    [
        analytics.http.client.IncompleteRead(b"partial"),
        TimeoutError("timed out"),
        (502, "bad gateway"),
    ],
    ids=["incomplete-read", "timeout", "5xx"],
)
def test_a_read_that_flakes_once_is_retried_and_succeeds(
    monkeypatch: pytest.MonkeyPatch, flake: tuple[int, str] | Exception
) -> None:
    client, transport = _client_over(monkeypatch, [flake, (200, '{"id": 1}')])
    assert client.project() == {"id": 1}
    assert transport.calls == ["GET", "GET"]


def test_the_hogql_query_post_is_a_read_and_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    client, transport = _client_over(monkeypatch, [(503, "busy"), (200, '{"results": [[1]]}')])
    assert client.hogql("select 1") == [[1]]
    assert transport.calls == ["POST", "POST"]


def test_a_create_is_never_retried_because_it_may_have_landed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, transport = _client_over(monkeypatch, [(502, "bad gateway"), (200, "{}")])
    with pytest.raises(analytics.PostHogError, match="HTTP 502"):
        client.create_action({"name": "x"})
    assert transport.calls == ["POST"]


def test_a_client_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    client, transport = _client_over(monkeypatch, [(403, "forbidden"), (200, "{}")])
    with pytest.raises(analytics.PostHogError, match="HTTP 403"):
        client.project()
    assert transport.calls == ["GET"]


def test_a_read_that_keeps_failing_raises_after_every_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outcomes: list[tuple[int, str] | Exception] = [(500, "down")] * analytics.HTTP_ATTEMPTS
    client, transport = _client_over(monkeypatch, outcomes)
    with pytest.raises(analytics.PostHogError, match=r"after 4 attempt"):
        client.project()
    assert len(transport.calls) == analytics.HTTP_ATTEMPTS


# ---------------------------------------------------------------------------
# (f) the dashboards the repo owns

REPO_CATALOG = CI.parent.parent / "libs" / "shared" / "ts" / "src" / "analytics" / "generated"
DASHBOARD = {
    "name": "HIL: what asks and why",
    "description": "d",
    "insights": [
        {
            "name": "Cards per tool",
            "description": "c",
            "hogql": [
                "SELECT properties.approval_id AS id, count() AS n",
                "FROM events WHERE event = 'hil:decision_submitted' AND {filters}",
                "GROUP BY id",
            ],
        }
    ],
}


def _live_dashboard(dashboard_id: int = 7) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the live dashboard and its one insight exactly as sync-dashboards writes them."""
    insight = {
        **analytics.dashboard_insight(DASHBOARD["insights"][0]),
        "id": 70,
        "dashboards": [dashboard_id],
        "saved": True,
    }
    return {
        "id": dashboard_id,
        "name": DASHBOARD["name"],
        "description": DASHBOARD["description"],
    }, insight


def test_the_repos_dashboards_read_only_what_the_catalog_has() -> None:
    """The dashboards.json this branch ships, against the catalog this branch generates."""
    catalog = analytics.Catalog.load(REPO_CATALOG / "analytics-catalog.json")
    dashboards = analytics._read_dashboards(analytics.DASHBOARDS_JSON)

    assert dashboards, "config/posthog/dashboards.json lists no dashboard"
    assert analytics.dashboard_ref_failures(dashboards, catalog) == []


def test_a_dashboard_query_on_a_property_its_event_lacks_is_named(catalog: Any) -> None:
    wrong = json.loads(json.dumps(DASHBOARD))
    wrong["insights"][0]["hogql"][0] = "SELECT properties.asked_because AS why, count() AS n"

    (failure,) = analytics.dashboard_ref_failures([wrong], catalog)

    assert failure.startswith("HIL: what asks and why › Cards per tool › ")
    assert "asked_because" in failure


def test_a_property_is_held_to_its_own_subquerys_event() -> None:
    """ran_because is the auto decision's, so reading it where only cards are selected is named."""
    catalog = analytics.Catalog.load(REPO_CATALOG / "analytics-catalog.json")
    joined = {
        "name": "D",
        "description": "d",
        "insights": [
            {
                "name": "Joined",
                "description": "j",
                "hogql": [
                    "SELECT cards.tool AS tool, count() AS n FROM (",
                    "    SELECT properties.approval_id AS approval_id, properties.tool_name AS tool",
                    "    FROM events WHERE event = 'hil:card_shown'",
                    "        AND properties.ran_because IS NOT NULL AND {filters}",
                    ") AS cards LEFT JOIN (",
                    "    SELECT properties.approval_id AS approval_id FROM events",
                    "    WHERE event = 'hil:decision_submitted'",
                    ") AS decided ON cards.approval_id = decided.approval_id",
                    "GROUP BY tool",
                ],
            }
        ],
    }

    (failure,) = analytics.dashboard_ref_failures([joined], catalog)

    assert failure.startswith("D › Joined › property ran_because")


def test_a_dashboard_that_matches_the_file_passes() -> None:
    dashboard, insight = _live_dashboard()
    assert analytics.dashboard_diff([DASHBOARD], [dashboard], [insight]) == []


def test_a_missing_dashboard_and_a_missing_or_changed_insight_each_fail() -> None:
    dashboard, insight = _live_dashboard()
    (missing,) = analytics.dashboard_diff([DASHBOARD], [], [insight])
    assert missing.startswith("HIL: what asks and why: missing from the project")

    elsewhere = {**insight, "dashboards": [8]}
    (unplaced,) = analytics.dashboard_diff([DASHBOARD], [dashboard], [elsewhere])
    assert "Cards per tool: missing from the dashboard" in unplaced

    edited = json.loads(json.dumps(insight))
    edited["query"]["source"]["query"] = "SELECT 1"
    (changed,) = analytics.dashboard_diff([DASHBOARD], [dashboard], [edited])
    assert "(insight 70): query differs" in changed
    assert "sync-dashboards --apply" in changed


def test_an_insight_the_file_no_longer_lists_is_reported_as_left() -> None:
    """A renamed insight is created under its new name; the old one stays on the dashboard and is named."""
    dashboard, insight = _live_dashboard()
    old = {**insight, "id": 71, "name": "Cards per tool (old name)"}

    (left,) = analytics.dashboard_diff([DASHBOARD], [dashboard], [insight, old])

    assert left.startswith("HIL: what asks and why › Cards per tool (old name) (insight 71): ")
    assert "not in dashboards.json" in left


def test_a_dashboard_whose_description_differs_fails_and_sync_updates_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dashboard, insight = _live_dashboard()
    stale = {**dashboard, "description": "an older description"}

    (changed,) = analytics.dashboard_diff([DASHBOARD], [stale], [insight])
    assert changed.startswith("HIL: what asks and why: description differs")

    project = _DashboardsProject([stale], [insight])
    code, _ = _sync_dashboards(monkeypatch, tmp_path, project, ["--apply"])
    assert (code, project.writes) == (0, [("update_dashboard", 7, {"description": "d"})])


class _DashboardsProject:
    """The dashboard and insight reads and writes sync-dashboards makes, recorded instead of sent."""

    def __init__(self, dashboards: list[dict[str, Any]], insights: list[dict[str, Any]]) -> None:
        self.live_dashboards, self.live_insights = dashboards, insights
        self.writes: list[tuple[str, int | None, dict[str, Any]]] = []

    def dashboards(self) -> list[dict[str, Any]]:
        return self.live_dashboards

    def insights(self) -> list[dict[str, Any]]:
        return self.live_insights

    def create_dashboard(self, fields: dict[str, Any]) -> dict[str, Any]:
        self.writes.append(("dashboard", None, fields))
        return {"id": 9, **fields}

    def create_insight(self, fields: dict[str, Any]) -> None:
        self.writes.append(("insight", None, fields))

    def update_insight(self, insight_id: int, fields: dict[str, Any]) -> None:
        self.writes.append(("update", insight_id, fields))

    def update_dashboard(self, dashboard_id: int, fields: dict[str, Any]) -> None:
        self.writes.append(("update_dashboard", dashboard_id, fields))


def _sync_dashboards(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, project: _DashboardsProject, args: list[str]
) -> tuple[int, list[tuple[str, ...]]]:
    spec = tmp_path / "dashboards.json"
    spec.write_text(json.dumps({"dashboards": [DASHBOARD]}))
    monkeypatch.setattr(analytics, "DASHBOARDS_JSON", spec)
    scopes_asked: list[tuple[str, ...]] = []

    def client(scopes: tuple[str, ...]) -> _DashboardsProject:
        scopes_asked.append(tuple(scopes))
        return project

    monkeypatch.setattr(analytics, "client_from_env", client)
    return analytics.main(["sync-dashboards", *args]), scopes_asked


def test_a_dry_run_plans_the_dashboard_and_its_insights_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _DashboardsProject([], [])

    code, scopes = _sync_dashboards(monkeypatch, tmp_path, project, [])

    assert (code, project.writes) == (0, [])
    assert scopes == [analytics.READ_SCOPES]
    assert "2 change(s) planned" in capsys.readouterr().out


def test_apply_creates_the_dashboard_then_its_insights_on_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project = _DashboardsProject([], [])

    code, scopes = _sync_dashboards(monkeypatch, tmp_path, project, ["--apply"])

    assert code == 0
    assert scopes == [(*analytics.READ_SCOPES, *analytics.DASHBOARD_WRITE_SCOPES)]
    assert project.writes == [
        ("dashboard", None, {"name": DASHBOARD["name"], "description": "d"}),
        (
            "insight",
            None,
            {
                **analytics.dashboard_insight(DASHBOARD["insights"][0]),
                "dashboards": [9],
                "saved": True,
            },
        ),
    ]


def test_apply_rewrites_only_an_insight_that_drifted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dashboard, insight = _live_dashboard()
    edited = json.loads(json.dumps(insight))
    edited["description"] = "edited in the UI"
    in_sync = _DashboardsProject([dashboard], [insight])
    drifted = _DashboardsProject([dashboard], [edited])

    _sync_dashboards(monkeypatch, tmp_path, in_sync, ["--apply"])
    _sync_dashboards(monkeypatch, tmp_path, drifted, ["--apply"])

    assert in_sync.writes == []
    assert drifted.writes == [("update", 70, analytics.dashboard_insight(DASHBOARD["insights"][0]))]


def test_sync_names_a_left_insight_and_never_writes_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dashboard, insight = _live_dashboard()
    old = {**insight, "id": 71, "name": "Cards per tool (old name)"}
    project = _DashboardsProject([dashboard], [insight, old])

    code, _scopes = _sync_dashboards(monkeypatch, tmp_path, project, ["--apply"])

    assert (code, project.writes) == (0, [])
    out = capsys.readouterr().out
    assert "left    HIL: what asks and why › Cards per tool (old name) (insight 71)" in out
    assert "0 change(s) applied" in out


@pytest.mark.parametrize(("held_to_live", "code"), [(True, 0), (False, 1)])
def test_the_dashboards_are_held_to_the_file_passed_as_live(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, held_to_live: bool, code: int
) -> None:
    """A PR that adds a dashboard passes while the project still matches master's file."""
    branch = tmp_path / "branch-dashboards.json"
    branch.write_text(json.dumps({"dashboards": [DASHBOARD]}))
    live = tmp_path / "live-dashboards.json"
    live.write_text(json.dumps({"dashboards": []}))
    monkeypatch.setattr(analytics, "DASHBOARDS_JSON", branch)
    monkeypatch.setattr(analytics, "CATALOG_JSON", tmp_path / "catalog.json")
    (tmp_path / "catalog.json").write_text(json.dumps(CATALOG_DOC))
    project = _CheckedProject(*_live_loop(analytics.Catalog.from_doc(CATALOG_DOC)))
    monkeypatch.setattr(analytics, "client_from_env", lambda scopes: project)
    for clean in (
        "_insight_failures",
        "settings_diff",
        "action_diff",
        "coverage_gaps",
        "loop_alert_diff",
    ):
        monkeypatch.setattr(analytics, clean, lambda *a: [])

    args = ["--live-dashboards", str(live)] if held_to_live else []
    assert analytics.main(["check", *args]) == code


def test_check_fails_a_branch_whose_dashboard_reads_a_property_the_catalog_lacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Held to master's file, the live dashboards pass; the branch's own query still fails the PR."""
    wrong = json.loads(json.dumps(DASHBOARD))
    wrong["insights"][0]["hogql"][0] = "SELECT properties.asked_because AS why, count() AS n"
    branch = tmp_path / "branch-dashboards.json"
    branch.write_text(json.dumps({"dashboards": [wrong]}))
    live = tmp_path / "live-dashboards.json"
    live.write_text(json.dumps({"dashboards": []}))
    monkeypatch.setattr(analytics, "DASHBOARDS_JSON", branch)
    monkeypatch.setattr(analytics, "CATALOG_JSON", tmp_path / "catalog.json")
    (tmp_path / "catalog.json").write_text(json.dumps(CATALOG_DOC))
    project = _CheckedProject(*_live_loop(analytics.Catalog.from_doc(CATALOG_DOC)))
    monkeypatch.setattr(analytics, "client_from_env", lambda scopes: project)
    for clean in (
        "_insight_failures",
        "settings_diff",
        "action_diff",
        "coverage_gaps",
        "loop_alert_diff",
    ):
        monkeypatch.setattr(analytics, clean, lambda *a: [])

    assert analytics.main(["check", "--live-dashboards", str(live)]) == 1
