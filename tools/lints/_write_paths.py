"""The repository writes and slow calls along each path through a function, as a finite summary.

A path is summarised by whether it makes a slow call, the writes before its first slow call,
the writes after its last, and its largest run of writes with no slow call between them. Each
run keeps at most two labelled writes, so a function's paths fall into a few dozen classes and
summaries over a recursive call graph reach a fixed point.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable
from dataclasses import dataclass

CAP = 2
Labels = tuple[str, ...]


@dataclass(frozen=True)
class Path:
    """One path's writes: the run before its first slow call, after its last, and its longest run."""

    slow: bool
    pre: Labels
    post: Labels
    worst: Labels

    @property
    def key(self) -> tuple[bool, int, int, int]:
        return (self.slow, len(self.pre), len(self.post), len(self.worst))

    def then(self, after: Path) -> Path:
        """Return this path followed by after."""
        if not self.slow and not after.slow:
            run = (self.pre + after.pre)[:CAP]
            return Path(False, run, run, run)
        if not self.slow:
            pre = (self.pre + after.pre)[:CAP]
            return Path(True, pre, after.post, _longest(after.worst, pre))
        if not after.slow:
            post = (self.post + after.pre)[:CAP]
            return Path(True, self.pre, post, _longest(self.worst, post))
        middle = (self.post + after.pre)[:CAP]
        return Path(True, self.pre, after.post, _longest(self.worst, after.worst, middle))

    def committed_together(self, label: str) -> Path:
        """Return the path of a unit_of_work block: its writes land as one, and nothing in it splits them."""
        wrote = bool(self.pre or self.post or self.worst)
        run = (label,) if wrote else ()
        return Path(False, run, run, run)


def _longest(*runs: Labels) -> Labels:
    return max(runs, key=len)


EMPTY = Path(False, (), (), ())
SLOW = Path(True, (), (), ())
Paths = dict[tuple[bool, int, int, int], Path]


def single(path: Path) -> Paths:
    return {path.key: path}


def union(*groups: Paths) -> Paths:
    out: Paths = {}
    for group in groups:
        for key, path in group.items():
            out.setdefault(key, path)
    return out


def extend(before: Paths, after: Paths) -> Paths:
    out: Paths = {}
    for a in before.values():
        for b in after.values():
            joined = a.then(b)
            out.setdefault(joined.key, joined)
    return out


# The IR a function body compiles to: only what moves writes and slow calls.
@dataclass(frozen=True)
class Effect:
    """A write, a slow call, or a call into an app function whose summary decides."""

    label: str
    path: Path | None = None
    callee: str | None = None


@dataclass(frozen=True)
class Seq:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Choice:
    arms: tuple[Node, ...]


@dataclass(frozen=True)
class Loop:
    head: Node
    body: Node
    orelse: Node


@dataclass(frozen=True)
class Try:
    body: Seq
    handlers: tuple[Node, ...]
    orelse: Node
    final: Node


@dataclass(frozen=True)
class Unit:
    label: str
    head: Node
    body: Node


@dataclass(frozen=True)
class Recovering:
    """A try that catches a write's failure and carries on: if its body writes, those writes commit alone."""

    attempt: Try


@dataclass(frozen=True)
class End:
    """A return or raise (leaves the function) or a break or continue (leaves the loop body)."""

    value: Node
    leaves_function: bool


Node = Effect | Seq | Choice | Loop | Try | Recovering | Unit | End


@dataclass
class Outcome:
    """Paths that run on past a node, that left the enclosing loop body, and that left the function."""

    through: Paths
    exited: Paths
    ended: Paths


Summaries = Callable[[str], Paths]


@dataclass
class _Runner:
    """Pushes paths through nodes, noting where each enclosing try body could raise into its handlers.

    A handler is entered by a call that raised: after a slow or app call (the wait happened, the
    callee may have written), before a write (a failed write wrote nothing).
    """

    summary: Summaries
    raise_points: list[list[Paths]]

    def note(self, paths: Paths) -> None:
        for points in self.raise_points:
            points.append(paths)

    def run(self, node: Node, start: Paths) -> Outcome:
        match node:
            case Effect():
                out = self._effect(node, start)
            case Seq():
                out = self.sequence(node.items, start)
            case Choice():
                out = _merge(
                    [self.run(arm, start) for arm in node.arms] or [Outcome(start, {}, {})]
                )
            case Loop():
                out = self._loop(node, start)
            case Try():
                out = self._try(node, start)
            case Unit():
                out = self._unit(node, start)
            case Recovering():
                out = self._recovering(node, start)
            case End():
                out = self._end(node, start)
        return out

    def _loop(self, node: Loop, start: Paths) -> Outcome:
        head = self.run(node.head, start)
        body = self.run(node.body, head.through)
        after = self.run(node.orelse, union(head.through, body.through, body.exited))
        return Outcome(after.through, after.exited, union(head.ended, body.ended, after.ended))

    def _end(self, node: End, start: Paths) -> Outcome:
        value = self.run(node.value, start)
        if node.leaves_function:
            return Outcome({}, {}, union(value.through, value.ended))
        return Outcome({}, value.through, value.ended)

    def _effect(self, node: Effect, start: Paths) -> Outcome:
        if node.callee is not None:
            after = extend(start, _as_one_call(self.summary(node.callee), node.label))
            self.note(after)
            return Outcome(after, {}, {})
        assert node.path is not None
        after = extend(start, single(node.path))
        self.note(start if node.path.pre else after)
        return Outcome(after, {}, {})

    def _try(self, node: Try, start: Paths) -> Outcome:
        points: list[Paths] = []
        self.raise_points.append(points)
        body = self.sequence(node.body.items, start)
        self.raise_points.pop()
        failed = union(*points) if points else start
        handlers = [self.run(h, failed) for h in node.handlers]
        orelse = self.run(node.orelse, body.through)
        main = _merge([Outcome(orelse.through, union(body.exited, orelse.exited), {}), *handlers])
        final = self.run(node.final, main.through)
        ended = union(body.ended, orelse.ended, main.ended, final.ended)
        return Outcome(final.through, union(main.exited, final.exited), ended)

    def _recovering(self, node: Recovering, start: Paths) -> Outcome:
        """Split around a try that recovers from a failed write: that write committed alone, as a failed statement aborts its unit."""
        probe = _Runner(self.summary, []).run(node.attempt.body, single(EMPTY))
        reached = union(probe.through, probe.exited, probe.ended)
        if not any(p.pre or p.post or p.worst for p in reached.values()):
            return self.run(node.attempt, start)
        return self.run(
            Seq((Effect("commits alone", SLOW), node.attempt, Effect("commits alone", SLOW))), start
        )

    def _unit(self, node: Unit, start: Paths) -> Outcome:
        head = self.run(node.head, start)
        outer, self.raise_points = self.raise_points, []
        inner = self.run(node.body, single(EMPTY))
        self.raise_points = outer
        self.note(head.through)
        return Outcome(
            extend(head.through, _committed(inner.through, node.label)),
            extend(head.through, _committed(inner.exited, node.label)),
            union(head.ended, extend(head.through, _committed(inner.ended, node.label))),
        )

    def sequence(self, items: Iterable[Node], start: Paths) -> Outcome:
        through = start
        exited: Paths = {}
        ended: Paths = {}
        for item in items:
            step = self.run(item, through)
            exited, ended = union(exited, step.exited), union(ended, step.ended)
            through = step.through
            if not through:
                break
        return Outcome(through, exited, ended)


def run(node: Node, start: Paths, summary: Summaries) -> Outcome:
    """Push the paths in start through node."""
    return _Runner(summary, []).run(node, start)


def _as_one_call(callee: Paths, at: str) -> Paths:
    """Return what a caller sees of a call: a step boundary if it may wait on slow work, else one write at most.

    A caller cannot hold a unit across a helper that may wait on a model or an outside API, so
    that helper's writes are its own steps, checked inside it.
    """
    if any(p.slow for p in callee.values()):
        return single(SLOW)
    if any(p.pre for p in callee.values()):
        wrote = Path(False, (at,), (at,), (at,))
        return union(single(wrote), single(EMPTY)) if EMPTY.key in callee else single(wrote)
    return single(EMPTY)


def _committed(paths: Paths, unit: str) -> Paths:
    return union(*(single(p.committed_together(unit)) for p in paths.values()))


def _merge(outcomes: list[Outcome]) -> Outcome:
    return Outcome(
        union(*(o.through for o in outcomes)),
        union(*(o.exited for o in outcomes)),
        union(*(o.ended for o in outcomes)),
    )


def label(call: ast.Call) -> str:
    return f"{ast.unparse(call.func)}:{call.lineno}"
