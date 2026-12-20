"""Each change here breaks the sandbox-budget model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="the cap is off by one: a call past the total still passes",
        text="    elif total > MAX_CALLS:",
        becomes="    elif total > MAX_CALLS + 1:",
        breaks="at_most_max_calls_pass",
    ),
    Mutant(
        change="the first call forgets to set the counter's TTL",
        text="    total_ttl = True\n",
        becomes="    total_ttl = False\n",
        breaks="the_counter_always_expires",
    ),
)
