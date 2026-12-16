"""The brief's run and unwritten counters, each series created at zero so its first increment shows."""

from prometheus_client import REGISTRY

from app.services.briefing.metrics import create_brief_run_series


def test_every_checked_call_has_an_unwritten_series_from_the_start() -> None:
    create_brief_run_series()

    for call in ("composition", "voice"):
        assert REGISTRY.get_sample_value("gaia_brief_unwritten_total", {"call": call}) is not None
    assert REGISTRY.get_sample_value("gaia_brief_unwritten_total", {"call": "None"}) is None
