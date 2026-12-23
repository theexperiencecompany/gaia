"""The built-in tasks that run their own pipeline instead of the agent turn, by key.

Only the task executor imports this: the pipelines sit on the agent stack (see registry
for the declared behaviour everything else reads).
"""

from collections.abc import Awaitable, Callable

from app.services.system_workflows.definitions.briefing_runs import BRIEFING_RUNS

#: A run in place of the agent turn, given its owner's id and returning the run's summary.
SystemRun = Callable[[str], Awaitable[str]]

SYSTEM_RUNS: dict[str, SystemRun] = {**BRIEFING_RUNS}
