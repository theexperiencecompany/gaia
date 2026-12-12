"""The app engine's error counter reads the SQLSTATE Postgres really sends."""

from __future__ import annotations

import asyncio

from prometheus_client import REGISTRY
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.metrics import create_db_error_series
from app.db.store_timing import instrument_postgres


def _errors(sqlstate_class: str) -> float:
    labels = {"sqlstate_class": sqlstate_class}
    return REGISTRY.get_sample_value("gaia_db_errors_total", labels) or 0.0


async def test_a_deadlock_is_counted_in_the_transaction_rollback_class(
    pg_engine: AsyncEngine,
) -> None:
    instrument_postgres(pg_engine)
    before = _errors("40")
    both_hold_their_first_lock = asyncio.Barrier(2)

    async def cross(first: int, second: int) -> None:
        async with pg_engine.begin() as connection:
            await connection.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": first})
            await both_hold_their_first_lock.wait()
            await connection.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": second})

    outcomes = await asyncio.gather(cross(1, 2), cross(2, 1), return_exceptions=True)

    assert len([outcome for outcome in outcomes if isinstance(outcome, DBAPIError)]) == 1
    assert _errors("40") == before + 1


async def test_a_statement_error_is_counted_by_its_own_class(pg_engine: AsyncEngine) -> None:
    instrument_postgres(pg_engine)
    before = _errors("22")

    async with pg_engine.connect() as connection:
        with pytest.raises(DBAPIError):
            await connection.execute(text("SELECT 1 / 0"))

    assert _errors("22") == before + 1


def test_the_error_series_the_alerts_read_exist_at_zero_under_their_class_names() -> None:
    create_db_error_series()

    assert _errors("40") >= 0.0
    assert REGISTRY.get_sample_value("gaia_db_errors_total", {"sqlstate_class": "40"}) is not None
    assert REGISTRY.get_sample_value("gaia_db_errors_total", {"sqlstate_class": "none"}) is not None
    assert REGISTRY.get_sample_value("gaia_db_errors_total", {"sqlstate_class": "None"}) is None
