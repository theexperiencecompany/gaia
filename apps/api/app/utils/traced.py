"""langsmith's traceable, keeping the traced function's signature."""

from typing import cast

from langsmith import traceable

from app.utils.callables import SameSignature


def traced(name: str) -> SameSignature:
    """Record each call of a function as a langsmith chain run called name."""
    # langsmith's own return type puts a keyword between P.args and P.kwargs, which no checker reads.
    return cast(SameSignature, traceable(name=name, run_type="chain"))
