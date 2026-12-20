"""Each change here breaks the connect-link model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="opening reads the link without deleting it, so every open is admitted",
        text="    if stored:\n        stored = False\n        admitted += 1",
        becomes="    if stored:\n        admitted += 1",
        breaks="one_open_per_link",
    ),
    Mutant(
        change="an open is admitted even after the link's lifetime ran out",
        text="    if stored:\n        stored = False\n        admitted += 1",
        becomes="    if stored or lapsed:\n        stored = False\n        admitted += 1",
        breaks="an_expired_link_admits_nobody",
    ),
)
