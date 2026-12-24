"""Merge several rankings of the same things into one."""

from collections import defaultdict
from collections.abc import Hashable, Sequence
from typing import TypeVar

from app.constants.memory import RRF_K

_Item = TypeVar("_Item", bound=Hashable)


def fuse(*rankings: tuple[float, Sequence[_Item]]) -> list[_Item]:
    """Reciprocal-rank fusion of (weight, ranking) pairs, best fused score first."""
    scores: defaultdict[_Item, float] = defaultdict(float)
    for weight, ranking in rankings:
        for rank, item in enumerate(ranking, RRF_K + 1):
            scores[item] += weight / rank
    return sorted(scores, key=lambda item: scores[item], reverse=True)
