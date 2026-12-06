"""Prometheus metrics for the ARQ background jobs, served on the API's /metrics.

A histogram of task durations and a counter of task outcomes, so the arq-worker
dashboard shows real latency percentiles instead of scraping logs. The
observations are recorded by app.workers.task_envelope.arq_task.
"""

from prometheus_client import Counter, Histogram

TASK_DURATION_SECONDS = Histogram(
    "arq_task_duration_seconds",
    "ARQ background task duration in seconds",
    labelnames=("task_name", "status"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600),
)

TASK_TOTAL = Counter(
    "arq_task_total",
    "Total number of ARQ tasks executed",
    labelnames=("task_name", "status"),
)
