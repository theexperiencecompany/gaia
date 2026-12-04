"""Browser-Use's own process-wide env switches, set by app/__init__.py before anything imports browser_use.

This module imports nothing: app/__init__.py reads it as every GAIA process starts.
"""

# Browser-Use's own env switches (browser_use/config.py), forced off in every GAIA
# process: the telemetry sends usage to its PostHog, the version check costs a
# PyPI request (up to 3 s) on every run. Cloud sync follows telemetry's value.
BROWSER_USE_PHONE_HOME_OFF: dict[str, str] = {
    "ANONYMIZED_TELEMETRY": "false",
    "BROWSER_USE_VERSION_CHECK": "false",
}

# Browser-Use's own per-event budgets (its TIMEOUT_<Event> overrides), as defaults
# an operator's environment still overrides. They are process-wide: Browser-Use
# creates these events itself, so no budget can be set per session.
BROWSER_USE_EVENT_TIMEOUTS: dict[str, str] = {
    # A first capture of a very long page took 24 to 35 s on Obscura (2026-09-19),
    # past Browser-Use's 15 s.
    "TIMEOUT_ScreenshotEvent": "60",
    # Every step's state read carries that screenshot: its budget plus Browser-Use's
    # own 30 s for the rest of the read.
    "TIMEOUT_BrowserStateRequestEvent": "90",
}
