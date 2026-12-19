"""Behaviours of a model to replay against the real code: one per leaf of the breadth-first tree.

Every reachable state is the end of the shortest path to it, and every such path is a prefix of a
path to a leaf, so replaying the leaf paths and comparing state after every step visits every
state the model checker reached.
"""

from collections import deque
import copy
from dataclasses import dataclass
from pathlib import Path

from tla_py.fingerprint import fingerprint
from tla_py.model import State, load_model


@dataclass(frozen=True)
class Step:
    """One action of a behaviour and the model's state right after it."""

    action: str
    arguments: tuple[object, ...]
    state: State


@dataclass(frozen=True)
class Behaviour:
    """A path from an initial state: the state it starts in and the steps it takes."""

    initial: State
    steps: tuple[Step, ...]


def leaf_behaviours(model_path: Path) -> list[Behaviour]:
    """Return the path to every leaf of the model's breadth-first state tree."""
    model = load_model(model_path)
    parents: dict[object, tuple[object | None, Step | None, State]] = {}
    has_child: set[object] = set()
    queue: deque[object] = deque()
    for state in model.initial_states:
        key = fingerprint(state)
        if key not in parents:
            parents[key] = (None, None, state)
            queue.append(key)
    while queue:
        key = queue.popleft()
        state = parents[key][2]
        for action in model.actions:
            for arguments in action.argument_lists:
                model.restore(state)
                action.call(arguments)
                after = model.snapshot()
                after_key = fingerprint(after)
                if after_key == key or after_key in parents:
                    continue
                parents[after_key] = (
                    key,
                    Step(action.name, arguments, copy.deepcopy(after)),
                    after,
                )
                has_child.add(key)
                queue.append(after_key)
    return [_path_to(parents, key) for key in parents if key not in has_child]


def _path_to(
    parents: dict[object, tuple[object | None, Step | None, State]], key: object
) -> Behaviour:
    steps: list[Step] = []
    current: object | None = key
    initial: State = {}
    while current is not None:
        parent, step, state = parents[current]
        if step is None:
            initial = state
        else:
            steps.append(step)
        current = parent
    return Behaviour(initial, tuple(reversed(steps)))
