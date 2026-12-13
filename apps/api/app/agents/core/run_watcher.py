"""Turn-budget watcher for one agent run: when to check in, extend, or wrap up.

Single owner of run-length policy. The segment loop asks it after every
segment; it owns the thresholds, the check-in prompt, and spawn-repeat
detection, so run-length rules cannot drift across call sites.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TypedDict, cast

from app.agents.core.run_progress import call_key


class WatchAction(StrEnum):
    """What the segment loop should do after a segment."""

    CONTINUE = "continue"
    CHECK_IN = "check_in"
    WRAP_UP = "wrap_up"


@dataclass(frozen=True)
class WatchConfig:
    """Turn thresholds for one run role; extensions shrink as check-ins mount."""

    first_checkin_turns: int
    extension_turns: tuple[int, ...]
    hard_turns: int


EXECUTOR_WATCH_CONFIG = WatchConfig(
    first_checkin_turns=50,
    extension_turns=(60, 40, 25),
    hard_turns=200,
)
SUBAGENT_WATCH_CONFIG = WatchConfig(
    first_checkin_turns=30,
    extension_turns=(25, 15),
    hard_turns=80,
)

# Urgency/filler words stripped before fingerprinting a delegated task, so a
# re-worded re-spawn ("RETRY ... NOW") still reads as the same sub-task.
_URGENCY_WORDS = frozenset(
    {
        "retry",
        "now",
        "urgently",
        "immediately",
        "asap",
        "please",
        "just",
        "again",
    }
)


def spawn_fingerprint(task: str) -> str:
    """Hash a delegated task by its content words, ignoring urgency filler."""
    words = [w for w in re.findall(r"[a-z0-9]+", task.lower()) if w not in _URGENCY_WORDS]
    return call_key(" ".join(words))


@dataclass(frozen=True)
class WatchDecision:
    """The watcher's ruling for one segment boundary."""

    action: WatchAction
    reason: str
    prompt: str | None = None


class _WatchStateData(TypedDict, total=False):
    """The persisted shape WatchState.from_dict parses."""

    turns: int
    checkins: int
    allow_until: int
    warned_no_progress: bool
    progress_baseline: int | None
    progress_offset: int
    pending_prompt: object


@dataclass(frozen=True)
class WatchState:
    """A watcher's full policy state, persisted so a pause resumes the same policy.

    Progress fields are absolute: the baseline is in offset-included units,
    and the offset carries the previous invocation's progress total so a
    resumed invocation's fresh progress counter stays comparable.
    """

    turns: int
    checkins: int
    allow_until: int
    warned_no_progress: bool
    progress_baseline: int | None
    progress_offset: int
    pending_prompt: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "turns": self.turns,
            "checkins": self.checkins,
            "allow_until": self.allow_until,
            "warned_no_progress": self.warned_no_progress,
            "progress_baseline": self.progress_baseline,
            "progress_offset": self.progress_offset,
            "pending_prompt": self.pending_prompt,
        }

    @classmethod
    def from_dict(cls, data: object) -> WatchState | None:
        """Parse persisted state, or None when the stored shape is not one."""
        if not isinstance(data, dict):
            return None
        typed: _WatchStateData = cast(_WatchStateData, data)
        pending_obj = typed.get("pending_prompt")
        if pending_obj is not None and not isinstance(pending_obj, str):
            return None
        pending: str | None = pending_obj
        try:
            baseline = typed.get("progress_baseline")
            return cls(
                turns=int(typed["turns"]),
                checkins=int(typed["checkins"]),
                allow_until=int(typed["allow_until"]),
                warned_no_progress=typed.get("warned_no_progress") is True,
                progress_baseline=None if baseline is None else int(baseline),
                progress_offset=int(typed["progress_offset"]),
                pending_prompt=pending,
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class WatchStats:
    """A run's watcher counters, for wide events and run analytics."""

    turns: int = 0
    segments: int = 0
    spawns: int = 0
    checkins: int = 0
    cut_reason: str | None = None

    def as_dict(self) -> dict[str, int | str | None]:
        return {
            "turns": self.turns,
            "segments": self.segments,
            "spawns": self.spawns,
            "checkins": self.checkins,
            "watch_cut": self.cut_reason,
        }


class RunWatcher:
    """Decide, per segment boundary, whether a run continues, checks in, or wraps up."""

    def __init__(self, config: WatchConfig, *, is_subagent: bool, initial_turns: int = 0) -> None:
        self._config = config
        self._is_subagent = is_subagent
        self._initial_turns = initial_turns
        self._allow_until = config.first_checkin_turns
        self._checkins = 0
        self._warned_no_progress = False  # pragma: no mutate
        self._progress_at_last_grant: int | None = None
        self._progress_offset = 0
        self._turns = initial_turns
        self._segments = 0
        self._spawns = 0
        self._repeated_spawn = False  # pragma: no mutate
        self._cut_reason: str | None = None
        self._pending_prompt: str | None = None

    def note_segment(self) -> None:
        """Count one finished segment of the run."""
        self._segments += 1

    def note_turns(self, turns: int) -> None:
        """Record this invocation's turn count, incl. a finishing segment."""
        self._turns = self._initial_turns + turns

    def note_spawns(self, spawn_tasks: Sequence[str]) -> None:
        """Record every delegated task so far, for repeat detection and stats."""
        fingerprints = [spawn_fingerprint(task) for task in spawn_tasks]
        self._spawns = len(fingerprints)
        self._repeated_spawn = (
            bool(fingerprints)
            and Counter(fingerprints).most_common(1)[0][1] >= 2  # pragma: no mutate
        )

    @property
    def pending_prompt(self) -> str | None:
        """The granted check-in prompt still owed to the agent, if delivery was deferred."""
        return self._pending_prompt

    def clear_pending(self) -> None:
        """Mark the owed check-in prompt delivered."""
        self._pending_prompt = None

    @property
    def at_hard_cap(self) -> bool:
        """Whether turns already spent (incl. before a resume) reach the hard cap."""
        return max(self._initial_turns, self._turns) >= self._config.hard_turns

    @property
    def stats(self) -> WatchStats:
        return WatchStats(
            turns=self._turns,
            segments=self._segments,
            spawns=self._spawns,
            checkins=self._checkins,
            cut_reason=self._cut_reason,
        )

    def observe(self, *, turns: int, progress: int) -> WatchDecision:
        """Rule on the latest segment: continue, check in with the agent, or wrap up.

        Turns counts this invocation only; initial turns carries the turns a
        resumed run already spent, so the budget spans pauses. Progress is
        the run's novel-result count from the loop guard.
        """
        total_turns = self._initial_turns + turns
        self._turns = total_turns

        if total_turns >= self._config.hard_turns:
            self._cut_reason = "turn_budget_exceeded"
            self._pending_prompt = None
            return WatchDecision(WatchAction.WRAP_UP, self._cut_reason)
        if total_turns < self._allow_until:
            return WatchDecision(WatchAction.CONTINUE, "within_budget")

        effective_progress = self._progress_offset + progress
        novel = (
            self._progress_at_last_grant is None
            or effective_progress > self._progress_at_last_grant
        )
        if not novel and self._warned_no_progress:
            self._cut_reason = "no_progress_after_checkin"
            self._pending_prompt = None
            return WatchDecision(WatchAction.WRAP_UP, self._cut_reason)
        if self._checkins >= len(self._config.extension_turns):
            self._cut_reason = "checkins_exhausted"
            self._pending_prompt = None
            return WatchDecision(WatchAction.WRAP_UP, self._cut_reason)

        extension = self._config.extension_turns[self._checkins]
        self._allow_until = total_turns + extension
        self._progress_at_last_grant = effective_progress
        self._checkins += 1
        self._warned_no_progress = not novel
        prompt = self._checkin_prompt(
            total_turns=total_turns,
            final_warning=not novel,
            repeated_spawn=self._repeated_spawn,
        )
        self._pending_prompt = prompt
        return WatchDecision(
            WatchAction.CHECK_IN,
            "no_progress" if not novel else "turn_checkin",
            prompt=prompt,
        )

    def snapshot(self, *, invocation_progress: int) -> WatchState:
        """Capture the full policy state, folding this invocation's progress in."""
        return WatchState(
            turns=self._turns,
            checkins=self._checkins,
            allow_until=self._allow_until,
            warned_no_progress=self._warned_no_progress,
            progress_baseline=self._progress_at_last_grant,
            progress_offset=self._progress_offset + invocation_progress,
            pending_prompt=self._pending_prompt,
        )

    @classmethod
    def restore(cls, config: WatchConfig, *, is_subagent: bool, state: WatchState) -> RunWatcher:
        """Rebuild a watcher from persisted state, continuing the same policy."""
        watcher = cls(config, is_subagent=is_subagent, initial_turns=state.turns)
        watcher._allow_until = state.allow_until
        watcher._checkins = state.checkins
        watcher._warned_no_progress = state.warned_no_progress
        watcher._progress_at_last_grant = state.progress_baseline
        watcher._progress_offset = state.progress_offset
        watcher._pending_prompt = state.pending_prompt
        return watcher

    def _checkin_prompt(
        self, *, total_turns: int, final_warning: bool, repeated_spawn: bool
    ) -> str:
        lines = [
            f"[Run check-in after {total_turns} turns on this job. "
            "Before continuing, answer briefly: "
            "(1) What have you verified as done so far? "
            "(2) What remains, and how many more turns do you honestly need? "
            "(3) Choose one: compact now (summarize your progress in your reply, "
            "drop raw dumps, and continue from that summary), change approach, "
            "split the remainder into a follow-up, "
        ]
        if self._is_subagent:
            lines.append("or wrap up with finish_task.]")
        else:
            lines.append(
                "delegate the next slice with spawn_subagent, or wrap up with finish_task.]"
            )
        if repeated_spawn:
            lines.append(
                "You have already delegated the same sub-task more than once; "
                "use the earlier results instead of spawning it again."
            )
        if final_warning:
            lines.append(
                "Your previous extension produced no new verified progress. "
                "Compact now and continue differently, or wrap up: continuing "
                "unchanged will end this run."
            )
        return "\n".join(lines)


def watcher_for(
    *, is_executor: bool, initial_turns: int = 0, state: WatchState | None = None
) -> RunWatcher:
    """Build the watcher for one run role, from persisted state or a turn seed."""
    config = EXECUTOR_WATCH_CONFIG if is_executor else SUBAGENT_WATCH_CONFIG
    if state is not None:
        return RunWatcher.restore(config, is_subagent=not is_executor, state=state)
    return RunWatcher(config, is_subagent=not is_executor, initial_turns=initial_turns)
