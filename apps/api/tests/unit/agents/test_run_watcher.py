"""Unit tests for run_watcher.py: turn budgets, check-ins, and spawn repeats."""

import pytest

from app.agents.core.run_progress import call_key
from app.agents.core.run_watcher import (
    SUBAGENT_WATCH_CONFIG,
    RunWatcher,
    WatchAction,
    WatchConfig,
    WatchState,
    WatchStats,
    spawn_fingerprint,
    watcher_for,
)

pytestmark = pytest.mark.unit

_CONFIG = WatchConfig(first_checkin_turns=10, extension_turns=(10, 5), hard_turns=30)

_HEADER = (
    "[Run check-in after {turns} turns on this job. Before continuing, answer briefly: "
    "(1) What have you verified as done so far? "
    "(2) What remains, and how many more turns do you honestly need? "
    "(3) Choose one: compact now (summarize your progress in your reply, "
    "drop raw dumps, and continue from that summary), change approach, "
    "split the remainder into a follow-up, "
)
_EXECUTOR_ENDING = "delegate the next slice with spawn_subagent, or wrap up with finish_task.]"
_SUBAGENT_ENDING = "or wrap up with finish_task.]"
_REPEATED_LINE = (
    "You have already delegated the same sub-task more than once; "
    "use the earlier results instead of spawning it again."
)
_FINAL_LINE = (
    "Your previous extension produced no new verified progress. "
    "Compact now and continue differently, or wrap up: continuing "
    "unchanged will end this run."
)


def _watcher(initial_turns: int = 0) -> RunWatcher:
    return RunWatcher(_CONFIG, is_subagent=False, initial_turns=initial_turns)


def _prompt(turns: int, ending: str, *extra: str) -> str:
    return "\n".join([_HEADER.format(turns=turns), ending, *extra])


class TestObserve:
    def test_a_fresh_watcher_reports_zeroed_stats(self) -> None:
        watcher = _watcher()

        assert watcher.stats == WatchStats()
        watcher.note_segment()
        watcher.note_segment()
        watcher.note_turns(3)

        assert watcher.stats.segments == 2
        assert watcher.stats.turns == 3

    def test_below_the_first_threshold_continues(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(turns=9, progress=3)

        assert decision.action is WatchAction.CONTINUE
        assert decision.reason == "within_budget"
        assert decision.prompt is None
        assert watcher.stats.checkins == 0

    def test_crossing_the_threshold_checks_in_and_grants_a_shrinking_extension(self) -> None:
        watcher = _watcher()

        first = watcher.observe(turns=10, progress=3)
        between = watcher.observe(turns=15, progress=4)
        second = watcher.observe(turns=20, progress=5)

        assert (first.action, first.reason) == (WatchAction.CHECK_IN, "turn_checkin")
        assert between.action is WatchAction.CONTINUE
        assert second.action is WatchAction.CHECK_IN
        assert watcher.stats.checkins == 2

    def test_the_hard_turn_cap_wraps_up(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(turns=30, progress=9)

        assert decision.action is WatchAction.WRAP_UP
        assert decision.reason == "turn_budget_exceeded"
        assert watcher.stats.cut_reason == "turn_budget_exceeded"

    def test_exhausted_extensions_wrap_up_even_with_progress(self) -> None:
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=10, extension_turns=(10,), hard_turns=100),
            is_subagent=False,
        )
        watcher.observe(turns=10, progress=1)

        decision = watcher.observe(turns=20, progress=2)

        assert decision.action is WatchAction.WRAP_UP
        assert decision.reason == "checkins_exhausted"
        assert watcher.stats.cut_reason == "checkins_exhausted"

    def test_no_progress_after_a_warning_wraps_up(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=3)

        warned = watcher.observe(turns=20, progress=3)
        wrapped = watcher.observe(turns=25, progress=3)

        assert warned.action is WatchAction.CHECK_IN
        assert warned.reason == "no_progress"
        assert warned.prompt == _prompt(20, _EXECUTOR_ENDING, _FINAL_LINE)
        assert wrapped.action is WatchAction.WRAP_UP
        assert wrapped.reason == "no_progress_after_checkin"

    def test_a_first_stall_after_successful_extensions_still_warns(self) -> None:
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=10, extension_turns=(10, 10, 10), hard_turns=100),
            is_subagent=False,
        )
        watcher.observe(turns=10, progress=1)
        watcher.observe(turns=20, progress=2)

        warned = watcher.observe(turns=30, progress=2)

        assert warned.action is WatchAction.CHECK_IN
        assert warned.reason == "no_progress"
        assert warned.prompt == _prompt(30, _EXECUTOR_ENDING, _FINAL_LINE)

    def test_initial_turns_from_a_resumed_run_count_toward_the_budget(self) -> None:
        watcher = _watcher(initial_turns=25)

        decision = watcher.observe(turns=5, progress=1)

        assert watcher.stats.turns == 30
        assert decision.action is WatchAction.WRAP_UP

    def test_a_resumed_run_at_the_hard_cap_is_exhausted_before_any_segment(self) -> None:
        assert watcher_for(is_executor=True, initial_turns=200).at_hard_cap
        assert not watcher_for(is_executor=True, initial_turns=199).at_hard_cap


class TestCheckinPrompt:
    def test_an_executor_checkin_prompt_is_exact(self) -> None:
        watcher = _watcher()

        decision = watcher.observe(turns=10, progress=1)

        assert decision.prompt == _prompt(10, _EXECUTOR_ENDING)

    def test_a_subagent_checkin_prompt_is_exact(self) -> None:
        watcher = RunWatcher(_CONFIG, is_subagent=True)

        decision = watcher.observe(turns=10, progress=1)

        assert decision.prompt == _prompt(10, _SUBAGENT_ENDING)


class TestSpawnFingerprint:
    def test_reworded_respawns_share_a_fingerprint(self) -> None:
        assert spawn_fingerprint("RETRY: check Gmail drafts NOW") == spawn_fingerprint(
            "check gmail drafts please"
        )

    def test_distinct_tasks_do_not_collide(self) -> None:
        assert spawn_fingerprint("check Gmail drafts") != spawn_fingerprint("send the Gmail drafts")

    def test_the_fingerprint_hashes_the_space_joined_words(self) -> None:
        assert spawn_fingerprint("check gmail drafts") == call_key("check gmail drafts")

    def test_a_repeated_spawn_is_named_at_checkin(self) -> None:
        watcher = _watcher()
        watcher.note_spawns(["check Gmail drafts", "check gmail drafts please"])

        decision = watcher.observe(turns=10, progress=1)

        assert decision.prompt == _prompt(10, _EXECUTOR_ENDING, _REPEATED_LINE)
        assert watcher.stats.spawns == 2


class TestSnapshotRestore:
    def test_a_snapshot_restores_the_same_extension_policy(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=5)
        watcher.observe(turns=15, progress=8)
        state = watcher.snapshot(invocation_progress=8)

        restored = RunWatcher.restore(_CONFIG, is_subagent=False, state=state)
        decision = restored.observe(turns=5, progress=1)

        assert restored.stats.checkins == 2
        assert restored.stats.turns == 20
        assert decision.action is WatchAction.CHECK_IN
        assert decision.reason == "turn_checkin"

    def test_a_restored_no_progress_warning_still_wraps_up(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=3)
        watcher.observe(turns=20, progress=3)
        state = watcher.snapshot(invocation_progress=3)

        restored = RunWatcher.restore(_CONFIG, is_subagent=False, state=state)
        decision = restored.observe(turns=5, progress=0)

        assert decision.action is WatchAction.WRAP_UP
        assert decision.reason == "no_progress_after_checkin"

    def test_state_round_trips_through_its_dict(self) -> None:
        watcher = _watcher(initial_turns=7)
        watcher.observe(turns=10, progress=4)
        state = watcher.snapshot(invocation_progress=6)

        parsed = WatchState.from_dict(state.to_dict())
        assert parsed is not None
        restored = RunWatcher.restore(_CONFIG, is_subagent=False, state=parsed)

        assert restored.stats.turns == state.turns
        assert restored.stats.checkins == state.checkins

    def test_a_snapshot_carries_the_progress_baseline_and_offset(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=5)
        watcher.observe(turns=15, progress=8)

        state = watcher.snapshot(invocation_progress=8)

        assert (state.progress_baseline, state.progress_offset) == (5, 8)

    def test_a_snapshot_carries_the_pending_checkin_prompt(self) -> None:
        watcher = _watcher()
        decision = watcher.observe(turns=10, progress=5)

        assert decision.prompt is not None
        assert watcher.pending_prompt == decision.prompt
        state = watcher.snapshot(invocation_progress=5)
        assert state.pending_prompt == decision.prompt

        restored = RunWatcher.restore(_CONFIG, is_subagent=False, state=state)
        assert restored.pending_prompt == decision.prompt
        restored.clear_pending()
        assert restored.pending_prompt is None
        assert restored.snapshot(invocation_progress=0).pending_prompt is None

    def test_a_wrap_up_clears_a_restored_pending_prompt(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=5)
        restored = RunWatcher.restore(
            _CONFIG,
            is_subagent=False,
            state=watcher.snapshot(invocation_progress=5),
        )

        decision = restored.observe(turns=20, progress=5)

        assert decision.action is WatchAction.WRAP_UP
        assert restored.pending_prompt is None

    def test_a_no_progress_wrap_up_clears_the_pending_prompt(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=5)
        restored = RunWatcher.restore(
            _CONFIG,
            is_subagent=False,
            state=watcher.snapshot(invocation_progress=5),
        )
        restored.observe(turns=10, progress=0)
        assert restored.pending_prompt is not None

        decision = restored.observe(turns=15, progress=0)

        assert decision.action is WatchAction.WRAP_UP
        assert decision.reason == "no_progress_after_checkin"
        assert restored.pending_prompt is None

    def test_an_exhausted_wrap_up_clears_the_pending_prompt(self) -> None:
        watcher = _watcher()
        watcher.observe(turns=10, progress=5)
        watcher.observe(turns=20, progress=8)
        assert watcher.pending_prompt is not None

        decision = watcher.observe(turns=25, progress=9)

        assert decision.action is WatchAction.WRAP_UP
        assert decision.reason == "checkins_exhausted"
        assert watcher.pending_prompt is None

    def test_a_restored_subagent_watcher_never_offers_delegation(self) -> None:
        watcher = RunWatcher(_CONFIG, is_subagent=True)
        watcher.observe(turns=10, progress=1)
        restored = RunWatcher.restore(
            _CONFIG, is_subagent=True, state=watcher.snapshot(invocation_progress=1)
        )

        decision = restored.observe(turns=10, progress=1)

        assert decision.prompt is not None
        assert "spawn_subagent" not in decision.prompt

    def test_the_factory_restores_subagent_state_without_delegation(self) -> None:
        watcher = RunWatcher(_CONFIG, is_subagent=True)
        watcher.observe(turns=10, progress=1)
        restored = watcher_for(is_executor=False, state=watcher.snapshot(invocation_progress=1))

        decision = restored.observe(turns=10, progress=1)

        assert decision.prompt is not None
        assert "spawn_subagent" not in decision.prompt

    def test_from_dict_rejects_corrupt_shapes(self) -> None:
        assert WatchState.from_dict("not-a-dict") is None
        assert WatchState.from_dict({}) is None
        assert WatchState.from_dict({"turns": "x"}) is None
        state = _watcher().snapshot(invocation_progress=0).to_dict()
        state["pending_prompt"] = 3
        assert WatchState.from_dict(state) is None


class TestWatcherFor:
    def test_the_subagent_role_uses_the_tighter_budget_without_delegation(self) -> None:
        watcher = watcher_for(is_executor=False)

        decision = watcher.observe(turns=SUBAGENT_WATCH_CONFIG.first_checkin_turns, progress=1)

        assert decision.action is WatchAction.CHECK_IN
        assert decision.prompt == _prompt(
            SUBAGENT_WATCH_CONFIG.first_checkin_turns, _SUBAGENT_ENDING
        )

    def test_the_executor_role_offers_delegation(self) -> None:
        watcher = watcher_for(is_executor=True)

        decision = watcher.observe(turns=50, progress=1)

        assert decision.prompt == _prompt(50, _EXECUTOR_ENDING)
