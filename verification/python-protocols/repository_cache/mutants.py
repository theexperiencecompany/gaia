"""Each change here breaks the cache's rule; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a writer stores the copy it saved, so the older of two saves can store last",
        text="        cached = -1\n",
        becomes='        cached = 1 if w == "w1" else 2\n',
        breaks="a_settled_cache_holds_the_newest_row",
    ),
    Mutant(
        change="a reader publishes the row it read without checking that a save came since",
        text="        if version == seen_version:\n",
        becomes="        if version >= seen_version:\n",
        breaks="a_settled_cache_holds_the_newest_row",
    ),
)
