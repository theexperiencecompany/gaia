"""mcp_use tells its makers nothing about our users' servers."""

from mcp_use.telemetry.telemetry import Telemetry


def test_mcp_use_has_nowhere_to_report_to() -> None:
    telemetry = Telemetry()

    assert telemetry._posthog_client is None
    assert telemetry._scarf_client is None
