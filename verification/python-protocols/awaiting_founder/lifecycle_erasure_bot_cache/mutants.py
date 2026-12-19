"""Each change here breaks the erasure model's rules; check.py proves TLC catches it."""

from harness.mutants import Mutant

MUTANTS = (
    Mutant(
        change="a bot request caches the user even after the users row is gone",
        text="    if row_exists:\n        cache = True",
        becomes="    cache = True",
        breaks="no_cached_copy_after_erasure",
    ),
    Mutant(
        change="a bot request answers from the cache without checking it is allowed after erasure",
        text="        authenticated_after_erase = authenticated_after_erase or erased\n        return",
        becomes="        authenticated_after_erase = True\n        return",
        breaks="erased_never_authenticates",
    ),
)
