"""Each change here breaks one of the executor-inbox model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a wake takes the busy lock even while a run holds it, so a second run starts",
        text='    deliverer = "done"\n    if lock == "":',
        becomes='    deliverer = "done"\n    if True:',
        breaks="at_most_one_run_holds_the_conversation",
    ),
    Mutant(
        change="the drain retires an entry it has only read, before the thread holds it",
        text='        if committed > 0:\n            inbox = "retired"\n        else:\n            staged[who] = True\n            phase[who] = "staged"',
        becomes='        inbox = "retired"\n        staged[who] = True\n        phase[who] = "staged"',
        breaks="the_inbox_loses_nothing_uncommitted",
    ),
    Mutant(
        change="the drain stages an entry the thread already holds, so it is committed twice",
        text='        if committed > 0:\n            inbox = "retired"\n        else:\n            staged[who] = True\n            phase[who] = "staged"',
        becomes='        staged[who] = True\n        phase[who] = "staged"',
        breaks="the_entry_is_committed_at_most_once",
    ),
    Mutant(
        change="a finished run never looks at the inbox again, so work landing after its last call is left behind",
        text='    elif inbox == "pending":\n        pending[who] = True\n        phase[who] = "carry"',
        becomes='    elif inbox == "pending":\n        phase[who] = "done"',
        breaks="a_late_entry_is_never_left_behind",
    ),
    Mutant(
        change="a decision a live run holds up loses its tag, so the run reads it as the user speaking",
        text="    read_as = work",
        becomes='    read_as = "request" if work == "decision" else work',
        breaks="delivered_work_is_read_as_what_it_is",
    ),
)
