"""Every background memory job is counted by how it ended."""

import pytest

from app.memory.metrics import MEMORY_JOB_TOTAL, MemoryJob, count_memory_job


@pytest.mark.unit
def test_a_job_that_ends_is_counted_as_ok_under_its_own_name() -> None:
    ok = MEMORY_JOB_TOTAL.labels(MemoryJob.RETAIN.value, "ok")
    before = ok._value.get()

    with count_memory_job(MemoryJob.RETAIN):
        pass

    assert ok._value.get() == before + 1
