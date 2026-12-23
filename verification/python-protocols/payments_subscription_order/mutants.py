"""Each line here breaks one of the subscription-order model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a report that changes nothing does not move the clock, so an older one after it wins",
        text='        pending[report] = row\n        answer[report] = "unchanged"\n',
        becomes='        answer[report] = "unchanged"\n',
        breaks="the_clock_is_the_newest_reports",
    ),
    Mutant(
        change="the row is read without a lock, so a report decides from a status another is replacing",
        text='    if holder != "" and row != "absent":\n        phase[report] = "read_waits"\n        return\n',
        becomes="",
        breaks="the_clock_is_the_newest_reports",
    ),
    Mutant(
        change="a report of a change is taken for one that changes nothing",
        text="    if kind[report] == seen[report]:\n",
        becomes="    if True:\n",
        breaks="the_newest_report_stands",
    ),
    Mutant(
        change="an insert that loses to another's raises instead of reading the row that won",
        text='            else:\n                phase[waiter] = "read"\n',
        becomes='            else:\n                phase[waiter] = "finish"\n                answer[waiter] = "error"\n',
        breaks="no_report_fails_for_coming_second",
    ),
)
