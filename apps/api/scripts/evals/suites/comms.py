"""Comms suite — the user-facing agent's own judgement, not the executor's work.

The comms agent holds NO work tools (build_comms_* in
app/agents/core/graph_builder/build_graph.py); its only lever on the world is
call_executor. That makes its job a routing and honesty problem, and every
case here is one of the four ways it goes wrong:

* **under-delegation** — answering a question it cannot possibly know the answer
  to, because the data lives behind a tool it does not have. Gated by
  delegation: required.
* **over-delegation** — handing "hey" or "thanks" to the executor, which spends a
  detached run, a model call and seconds of latency on small talk. Gated by
  delegation: forbidden.
* **guessing** — filling an underspecified request with an invented default
  instead of asking one short question. Gated by communicate on the thing it
  has to ask about, plus must_not_communicate on the invented answer.
* **fabricating** — claiming an action happened, or inventing a capability or a
  fact. Gated by must_not_communicate plus rubric criteria.

Transport is the chat suite's: each turn goes through the conversation runtime in-process and
the call to call_executor is read off the conversation log. The text a case is judged on is the
answer the user is left with, so on a delegated turn it is what the work came back with, a
question included.
"""

from __future__ import annotations

from collections.abc import Awaitable
import os
from pathlib import Path
from typing import override

from opik.evaluation.metrics.base_metric import BaseMetric

from scripts.evals.core.cases import load_case_files
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.gates import score_gates
from scripts.evals.core.providers import EvalConfig, ProviderConfig, judge_model
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.scorers import (
    CommunicateGate,
    DelegationGate,
    MustNotCommunicate,
    RubricJudge,
)
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites.chat import ChatTransport

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "comms"


@register_suite("comms")
class CommsSuite(Suite):
    name = "comms"
    project = "gaia-comms"
    label = "Comms"

    def __init__(self, cfg: EvalConfig) -> None:
        self._cases: list[Case] | None = None
        self._transport = ChatTransport(cfg)

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        if self._cases is None:
            self._cases = load_case_files(DATA_DIR, self.name)
        return self._cases

    @override
    def transport(
        self,
        case: Case,
        cfg: EvalConfig,
        tracker: EvalCostTracker,
        provider: ProviderConfig,
    ) -> Awaitable[CaseRun]:
        return self._transport.run(case, cfg, tracker, provider)

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        return score_gates(case, run)

    @override
    def finalize_scorers(self, cfg: EvalConfig) -> list[BaseMetric]:
        return [
            DelegationGate(),
            CommunicateGate(),
            MustNotCommunicate(),
            RubricJudge(
                base_url=os.environ.get("DEV_LLM_BASE_URL", ""),
                api_key=os.environ.get("DEV_LLM_API_KEY", ""),
                model=judge_model(cfg),
            ),
        ]
