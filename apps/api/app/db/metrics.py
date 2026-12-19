"""The app engine's Postgres health, the signals the database alert rules read.

Pool wait is how long a checkout waited for a connection (a checkout that timed out lands
past every finite bucket). Statements count the ones that returned; errors count the ones
that raised, by SQLSTATE class: 40 is a lost deadlock or serialization conflict, none an
error the driver gave no SQLSTATE (a dropped connection, a client timeout).
"""

from typing import Final

from prometheus_client import Counter, Histogram

from app.utils.prometheus_registry import register_once

#: The label value for an error that carries no SQLSTATE.
NO_SQLSTATE: Final = "none"
#: SQLSTATE class 40, transaction rollback: a lost deadlock (40P01) or serialization (40001).
TRANSACTION_ROLLBACK_CLASS: Final = "40"

#: Edges around the 0.5s pool-wait alert threshold, topped by the 30s pool_timeout.
_POOL_WAIT_BUCKETS: Final[tuple[float, ...]] = (
    0.001,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2.5,
    5,
    10,
    30,
)

#: Edges around the 1s slow-statement alert threshold, topped by the 2min statement_timeout.
_STATEMENT_BUCKETS: Final[tuple[float, ...]] = (
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1,
    2.5,
    5,
    10,
    30,
    120,
)

POOL_WAIT_SECONDS = register_once(
    "gaia_db_pool_wait_seconds",
    lambda: Histogram(
        name="gaia_db_pool_wait_seconds",
        documentation="Seconds a checkout from the app's Postgres pool waited for a connection",
        buckets=_POOL_WAIT_BUCKETS,
    ),
)

STATEMENT_SECONDS = register_once(
    "gaia_db_statement_seconds",
    lambda: Histogram(
        name="gaia_db_statement_seconds",
        documentation="Seconds each statement the app's Postgres engine ran took to return",
        buckets=_STATEMENT_BUCKETS,
    ),
)

ERRORS_TOTAL = register_once(
    "gaia_db_errors_total",
    lambda: Counter(
        name="gaia_db_errors_total",
        documentation="Errors the app's Postgres engine raised, by SQLSTATE class",
        labelnames=("sqlstate_class",),
    ),
)


def create_db_error_series() -> None:
    """Create the error series the alert rules read at zero, so their first increment is visible."""
    for sqlstate_class in (TRANSACTION_ROLLBACK_CLASS, NO_SQLSTATE):
        ERRORS_TOTAL.labels(sqlstate_class)
