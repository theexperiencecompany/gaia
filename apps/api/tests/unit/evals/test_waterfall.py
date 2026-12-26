"""Unit tests for the text waterfall interval math, rendering, and comparison."""

import json
from pathlib import Path
import sys

import pytest
from scripts.evals import __main__ as evals_main
from scripts.evals.core.waterfall import (
    CaseTrace,
    Milestone,
    Span,
    compute_stats,
    load_journal_traces,
    render_case_waterfall,
    render_compare_waterfall,
    render_run_summary,
)


@pytest.mark.unit
class TestWaterfall:
    def test_interval_union_overlap_and_gap_detection(self) -> None:
        spans = (
            Span("comms:gpt-5.6-luna", "comms", 0, 1000, ttft_ms=400, usd=0.001, prefix="aaa"),
            Span("embed:small", "embed", 200, 900, usd=0.0001),
            Span("worker:gpt-6-luna", "worker", 1500, 3000, usd=0.002, prefix="bbb"),
            Span("memory:flash", "memory", 1600, 4000, usd=0.0005, off_critical_path=True),
        )
        milestones = (Milestone(1050, 'ack: "On it."'),)
        stats = compute_stats(spans, wall_ms=3000, milestones=milestones)

        assert stats.wall_ms == 3000
        assert stats.union_busy_ms == 2500
        assert stats.sum_span_ms == 3200
        assert stats.overlap_saved_ms == 700
        assert stats.overlap_ratio == pytest.approx(1.28)
        assert stats.gaps == ((1000, 1500),)
        assert stats.gap_total_ms == 500
        assert stats.ttfa_ms == 1050
        assert stats.total_usd == pytest.approx(0.0036)

    def test_renders_cache_bust_gap_milestone_and_bg_marker(self) -> None:
        trace = CaseTrace(
            name="sample-case",
            wall_ms=3000,
            status="passed",
            spans=(
                Span(
                    "comms:gpt-5.6-luna",
                    "comms",
                    0,
                    800,
                    ttft_ms=300,
                    input_tokens=1000,
                    cached_tokens=900,
                    usd=0.001,
                    prefix="p1",
                ),
                Span(
                    "comms:gpt-5.6-luna",
                    "comms",
                    1200,
                    2000,
                    input_tokens=1200,
                    cached_tokens=0,
                    usd=0.002,
                    prefix="p2",
                ),
                Span("memory:flash", "memory", 1300, 2500, usd=0.0003, off_critical_path=True),
            ),
            milestones=(Milestone(850, 'ack: "Checking inbox."'),),
        )
        rendered = render_case_waterfall(trace)
        assert "*CACHE_BUST*" in rendered
        assert "[gap / tools / queue / db]" in rendered
        assert 'MILESTONE  ack: "Checking inbox."' in rendered
        assert "(bg)" in rendered
        assert "overlap_saved=" in rendered

    def test_legacy_journal_marks_approx_serial_and_compares(self, tmp_path: Path) -> None:
        base_j = tmp_path / "base" / "journal.jsonl"
        exp_j = tmp_path / "exp" / "journal.jsonl"
        base_j.parent.mkdir()
        exp_j.parent.mkdir()
        base_j.write_text(
            json.dumps(
                {
                    "case_id": "c1",
                    "status": "passed",
                    "duration_s": 5.0,
                    "wire": {
                        "each": [
                            {
                                "path": "/v1/responses",
                                "model": "gpt-5.6-luna",
                                "input": 10000,
                                "cached": 9000,
                                "ms": 2000,
                                "usd": 0.004,
                            }
                        ]
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        exp_j.write_text(
            json.dumps(
                {
                    "case_id": "c1",
                    "status": "passed",
                    "duration_s": 3.0,
                    "wire": {
                        "each": [
                            {
                                "path": "/v1/responses",
                                "model": "gpt-5.6-luna",
                                "input": 5000,
                                "cached": 4500,
                                "start_ms": 0,
                                "ms": 1500,
                                "ttft_ms": 400,
                                "usd": 0.002,
                            }
                        ]
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        base_traces = load_journal_traces(base_j)
        exp_traces = load_journal_traces(exp_j)
        assert base_traces[0].approx_serial is True
        assert exp_traces[0].approx_serial is False
        assert "[approx-serial" in render_case_waterfall(base_traces[0])
        assert "-50.0%" in render_compare_waterfall("base", base_traces, "exp", exp_traces)
        assert "WATERFALL SUMMARY: exp" in render_run_summary("exp", exp_traces, top=1)

    def test_compare_formats_signed_deltas_and_filters_to_matched_cases(self) -> None:
        base = (
            CaseTrace(
                "shared",
                wall_ms=5000,
                status="passed",
                spans=(Span("c", "comms", 0, 5000, usd=0.01),),
            ),
        )
        exp = (
            CaseTrace(
                "shared",
                wall_ms=3000,
                status="passed",
                spans=(Span("c", "comms", 0, 3000, usd=0.004),),
            ),
            CaseTrace(
                "extra-only-in-exp",
                wall_ms=9000,
                status="failed",
                spans=(Span("c", "comms", 0, 9000, usd=0.99),),
            ),
        )
        rendered = render_compare_waterfall("base", base, "exp", exp)
        assert "matched=1 of 1 vs 2" in rendered
        assert "-2.00s" in rendered
        assert "$0.00400" in rendered
        assert "0.99" not in rendered
        assert "1/1" in rendered

        slower = render_compare_waterfall(
            "base",
            (CaseTrace("shared", wall_ms=2000, status="passed"),),
            "exp",
            (CaseTrace("shared", wall_ms=3500, status="passed"),),
        )
        assert "+1.50s" in slower

    def test_waterfall_cli_skips_suite_loading(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        journal = tmp_path / "run" / "journal.jsonl"
        journal.parent.mkdir()
        journal.write_text(
            json.dumps(
                {
                    "case_id": "c1",
                    "status": "passed",
                    "duration_s": 1.0,
                    "wire": {
                        "each": [
                            {
                                "path": "/v1/responses",
                                "model": "gpt-5.6-luna",
                                "input": 1000,
                                "cached": 500,
                                "start_ms": 0,
                                "ms": 500,
                                "usd": 0.001,
                            }
                        ]
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )

        def _fail_if_called() -> None:
            pytest.fail("_load_suites() must not run for waterfall")

        monkeypatch.setattr(evals_main, "_load_suites", _fail_if_called)
        monkeypatch.setattr(sys, "argv", ["evals", "waterfall", "--run", str(journal)])

        assert evals_main.main() == 0
        assert "WATERFALL SUMMARY: run" in capsys.readouterr().out
