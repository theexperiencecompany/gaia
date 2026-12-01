"""
Prometheus metrics for the ARQ background worker.

Exposes a histogram of task durations and a counter of task outcomes so the
arq-worker dashboard can show real latency percentiles instead of scraping logs.
The observations are recorded by app.workers.task_envelope.arq_task.

A standalone HTTP server is started in startup() on the port configured via
ARQ_METRICS_PORT (default 9100). Prometheus scrapes this endpoint via the
arq_worker job in prometheus.yml.

This module also re-registers the FsOps Prometheus collectors (declared on
the default registry in app/services/storage/metrics.py) onto the worker's
custom REGISTRY so the same fs_op_* metric families show up at
/metrics for the worker process too.
"""

from __future__ import annotations

import contextlib
from typing import ParamSpec, TypeVar

from prometheus_client import CollectorRegistry, Counter, Histogram, start_http_server

from app.agents.llm.metrics import LLM_CALL_TOTAL, LLM_FALLBACK_TOTAL, create_llm_series
from app.services.briefing.metrics import BRIEF_RUN_TOTAL, create_brief_run_series
from app.services.briefing.scouts.metrics import ALL_SCOUT_COLLECTORS, create_alerted_scout_series
from app.services.connectors.limits import (
    CONNECTOR_RUNNER_SECONDS_TOTAL,
    create_connector_runner_series,
)
from app.services.latency_metrics import ALL_COLLECTORS, create_chat_turn_series
from app.services.links.metrics import LINK_MINT_TOTAL, create_link_mint_series
from app.services.scheduler_metrics import ALL_SCHEDULER_COLLECTORS, create_scheduled_task_series
from app.services.storage.metrics import (
    _FS_OP_BYTES_TOTAL,
    _FS_OP_DURATION_SECONDS,
    _FS_OP_IN_FLIGHT,
    _FS_OP_LAST_SEEN,
    _FS_OP_TOTAL,
    _SANDBOX_POOL_SIZE,
)
from app.services.workflow.playbook.metrics import ALL_PLAYBOOK_COLLECTORS, create_alerted_series

T = TypeVar("T")
P = ParamSpec("P")

REGISTRY = CollectorRegistry()

TASK_DURATION_SECONDS = Histogram(
    "arq_task_duration_seconds",
    "ARQ background task duration in seconds",
    labelnames=("task_name", "status"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600),
    registry=REGISTRY,
)

TASK_TOTAL = Counter(
    "arq_task_total",
    "Total number of ARQ tasks executed",
    labelnames=("task_name", "status"),
    registry=REGISTRY,
)

# Cross-registers the FsOps collectors so the worker's /metrics mirrors the
# API's — same instances, so record_fs_op observations surface on both.
# tool_bash_exit_code_total is NOT mirrored: bash_tool never runs from ARQ.
for _collector in (
    _FS_OP_DURATION_SECONDS,
    _FS_OP_BYTES_TOTAL,
    _FS_OP_TOTAL,
    _FS_OP_LAST_SEEN,
    _FS_OP_IN_FLIGHT,
    _SANDBOX_POOL_SIZE,
    # Turn and executor latency: the sweep and re-dispatched runs emit here.
    *ALL_COLLECTORS,
    # Playbook decisions and replays: workflow runs execute on the worker.
    *ALL_PLAYBOOK_COLLECTORS,
    # Briefing runs by outcome: briefs run on the worker.
    BRIEF_RUN_TOTAL,
    # Brief scout turns: briefs run on the worker.
    *ALL_SCOUT_COLLECTORS,
    # Short-link mints: briefs and workflow results attach links on the worker.
    LINK_MINT_TOTAL,
    # Model calls and fallbacks: briefs, workflows and the sweep call models on the worker.
    LLM_CALL_TOTAL,
    LLM_FALLBACK_TOTAL,
    # Connector runner time: workflows and re-dispatched runs call connectors on the worker.
    CONNECTOR_RUNNER_SECONDS_TOTAL,
    # Scheduled task fires, lateness and reaps: the worker claims and reaps them.
    *ALL_SCHEDULER_COLLECTORS,
):
    # Already registered on this registry (re-import under reload).
    with contextlib.suppress(ValueError):
        REGISTRY.register(_collector)


def start_metrics_server(port: int) -> None:
    """Start the Prometheus metrics HTTP server on the given port, the alerted series already at zero."""
    create_alerted_series()
    create_brief_run_series()
    create_alerted_scout_series()
    create_link_mint_series()
    create_chat_turn_series()
    create_llm_series()
    create_connector_runner_series()
    create_scheduled_task_series()
    start_http_server(port, registry=REGISTRY)
