"""Tests for per-run timing aggregation and scope isolation."""

import pytest

from app.services.run_timings import (
    current_run_timings,
    record_llm_timing,
    record_llm_ttft,
    record_phase_timing,
    record_tool_timing,
    run_timings_scope,
)


@pytest.mark.unit
def test_recording_outside_scope_is_a_safe_noop() -> None:
    assert current_run_timings() is None
    record_llm_timing(120.0)
    record_llm_ttft(45.0)
    record_tool_timing("bash", 250.0)
    record_phase_timing("prep", 18.0)
    assert current_run_timings() is None


@pytest.mark.unit
def test_run_timings_scope_accumulates_and_rolls_up_per_tool() -> None:
    with run_timings_scope() as timings:
        record_phase_timing("prep", 42.34)
        record_phase_timing("sandbox_acquire", 1200.5)
        record_llm_ttft(310.2)
        record_llm_ttft(999.0)  # First TTFT wins.
        record_llm_timing(1100.0)
        record_llm_timing(850.5)
        record_tool_timing("bash", 400.0, failed=False)
        record_tool_timing("bash", 950.3, failed=True)
        record_tool_timing("web_search_tool", 620.0, failed=False)

        event = timings.to_wide_event()

    assert current_run_timings() is None
    assert event["prep_ms"] == 42.3
    assert event["sandbox_acquire_ms"] == 1200.5
    assert event["first_llm_ttft_ms"] == 310.2
    assert event["llm_calls"] == 2
    assert event["llm_ms"] == 1950.5
    assert event["tool_calls"] == 3
    assert event["tool_ms"] == 1970.3
    assert event["by_tool"] == {
        "bash": {"calls": 2, "total_ms": 1350.3, "max_ms": 950.3, "errors": 1},
        "web_search_tool": {"calls": 1, "total_ms": 620.0, "max_ms": 620.0, "errors": 0},
    }


@pytest.mark.unit
def test_nested_scopes_isolate_inner_run_and_restore_outer() -> None:
    with run_timings_scope() as outer:
        record_tool_timing("web_search_tool", 100.0)
        with run_timings_scope() as inner:
            record_tool_timing("bash", 500.0)
            assert len(inner.tools) == 1
        assert current_run_timings() is outer
        assert [t.name for t in outer.tools] == ["web_search_tool"]
