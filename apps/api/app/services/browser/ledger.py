"""Every model call one browser run makes: which component, how long, what it cost.

The run's spend is metered from it; nothing here decides anything.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum


class CallComponent(StrEnum):
    """Which part of the run made a model call."""

    JEV = "jev"
    TEXT = "text"
    AGENT = "agent"


@dataclass(frozen=True)
class ModelCall:
    component: CallComponent
    provider: str
    model: str
    latency_ms: int
    #: The whole prompt, cached tokens included.
    input_tokens: int
    output_tokens: int
    #: What the provider reported the call cost; None when it reports nothing.
    cost_usd: float | None = None
    #: The part of the prompt the provider served from its cache, billed at its cached rate.
    cached_tokens: int = 0


@dataclass
class RunLedger:
    """The run's model calls, in the order they finished."""

    #: Told of each call as it lands, so spend is metered while the run is still going.
    on_call: Callable[[ModelCall], None] | None = None
    calls: list[ModelCall] = field(default_factory=list)

    def add(self, call: ModelCall) -> None:
        self.calls.append(call)
        if self.on_call is not None:
            self.on_call(call)
