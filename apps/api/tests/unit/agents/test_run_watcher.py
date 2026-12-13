"""Unit tests for run_watcher.py: turn budgets, check-ins, and spawn repeats."""

import pytest

from app.agents.core.run_watcher import (
    SUBAGENT_WATCH_CONFIG,
    RunWatcher,
    WatchAction,
    WatchConfig,
    spawn_fingerprint,
    watcher_for,
)

pytestmark = pytest.mark.unit

_CONFIG = WatchConfig(first_checkin_turns=10, extension_turns=(10, 5), hard_turns=30)


def _watcher(**kwargs: object) -> RunWatcher:
    return RunWatcher(_CONFIG, is_subagent=False, **kwargs)  # type: ignore[arg-type]


class TestObserve:
    def test_below_the_first_threshold_continues(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(turns=9, progress=3, spawn_tasks=[])

        assert decision.action is WatchAction.CONTINUE
        assert watcher.stats.checkins == 0

    def test_crossing_the_threshold_checks_in_and_grants_a_shrinking_extension(self) -> None:
        watcher = _watcher()

        first = watcher.observe(turns=10, progress=3, spawn_tasks=[])
        second = watcher.observe(turns=20, progress=5, spawn_tasks=[])

        assert first.action is WatchAction.CHECK_IN
        assert second.action is WatchAction.CHECK_IN
        assert watcher.stats.checkins == 2

    def test_the_hard_turn_cap_wraps_up(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(turns=30, progress=9, spawn_tasks=[])

        assert decision.action is WatchAction.WRAP_UP
        assert decision.reason == "turn_budget_exceeded"
        assert watcher.stats.cut_reason == "turn_budget_exceeded"

    def test_no_progress_after_a_warning_wraps_up(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=3, spawn_tasks=[])

        warned = watcher.observe(turns=20, progress=3, spawn_tasks=[])
        wrapped = watcher.observe(turns=25, progress=3, spawn_tasks=[])

        assert warned.action is WatchAction.CHECK_IN
        assert "no new verified progress" in (warned.prompt or "").lower()
        assert wrapped.action is WatchAction.WRAP_UP
        assert wrapped.reason == "no_progress_after_checkin"

    def test_initial_turns_from_a_resumed_run_count_toward_the_budget(self) -> None:
        watcher = _watcher(initial_turns=25)

        decision = watcher.observe(turns=5, progress=1, spawn_tasks=[])

        assert watcher.stats.turns == 30
        assert decision.action is WatchAction.WRAP_UP


class TestCheckinPrompt:
    def test_an_executor_checkin_offers_delegation(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(turns=10, progress=1, spawn_tasks=[])

        assert decision.prompt is not None
        assert "spawn_subagent" in decision.prompt
        assert "how many more turns" in decision.prompt

    def test_a_subagent_checkin_never_offers_delegation(self) -> None:
        watcher = RunWatcher(_CONFIG, is_subagent=True)

        decision = watcher.observe(turns=10, progress=1, spawn_tasks=[])

        assert decision.prompt is not None
        assert "spawn_subagent" not in decision.prompt


class TestSpawnFingerprint:
    def test_reworded_respawns_share_a_fingerprint(self) -> None:
        assert spawn_fingerprint("RETRY: check Gmail drafts NOW") == spawn_fingerprint(
            "check gmail drafts please"
        )

    def test_distinct_tasks_do_not_collide(self) -> None:
        assert spawn_fingerprint("check Gmail drafts") != spawn_fingerprint("send the Gmail drafts")

    def test_a_repeated_spawn_is_named_at_checkin(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(
            turns=10,
            progress=1,
            spawn_tasks=["check Gmail drafts", "check gmail drafts please"],
        )

        assert decision.prompt is not None
        assert "same sub-task more than once" in decision.prompt
        assert watcher.stats.spawns == 2


class TestWatcherFor:
    def test_the_subagent_role_uses_the_tighter_budget(self) -> None:
        watcher = watcher_for(is_executor=False)

        decision = watcher.observe(
            turns=SUBAGENT_WATCH_CONFIG.first_checkin_turns, progress=1, spawn_tasks=[]
        )

        assert decision.action is WatchAction.CHECK_IN
