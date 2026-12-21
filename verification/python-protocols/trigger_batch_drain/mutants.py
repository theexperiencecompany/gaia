"""Each change here breaks one of the batch model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a drain clears the buffer without taking its events",
        text="    taken = taken + buffer\n",
        becomes="    taken = taken\n",
        breaks="no_event_lost",
    ),
    Mutant(
        change="a drain reads the buffer without deleting it, so the next drain takes it again",
        text="    buffer = []\n\n\ndef finish",
        becomes="    buffer = buffer\n\n\ndef finish",
        breaks="none_delivered_twice",
    ),
)
