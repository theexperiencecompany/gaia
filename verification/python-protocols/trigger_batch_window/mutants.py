"""Each change here breaks one of the batch-window model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="an event enqueues its own drain job even while the window's job is queued or running",
        text='    if window == "none":\n        window = "queued"\n        jobs_in_window += 1',
        becomes='    if True:\n        window = "queued"\n        jobs_in_window += 1',
        breaks="one_job_per_window",
    ),
    Mutant(
        change="a run that ends with events buffered schedules no follow-up",
        text="    if len(buffer) > 0:\n        refill_jobs += 1",
        becomes="    if False:\n        refill_jobs += 1",
        breaks="nothing_stranded_when_idle",
    ),
)
