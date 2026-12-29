"""Prometheus metrics for the execute tool dispatch layer.

Lives in its own lightweight module so load_metrics() at server startup can
register the counter without importing dispatch.py and its LangChain/LangSmith
dependency tree.
"""

from prometheus_client import Counter

from app.utils.prometheus_registry import register_once

# Health metric of the proxy migration: invalid_args/ok is the
# retries-per-successful-action ratio. Charted in Grafana; labels are the
# closed outcome set below, never tool names (unbounded cardinality).
EXECUTE_DISPATCH_TOTAL = register_once(
    "gaia_execute_dispatch_total",
    lambda: Counter(
        "gaia_execute_dispatch_total",
        "Proxied tool dispatches by outcome",
        ["outcome"],
    ),
)
