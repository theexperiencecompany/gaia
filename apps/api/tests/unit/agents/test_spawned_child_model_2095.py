"""Regression for #2095: a spawned child's stack got no model, so every spawn skipped summarization."""

from typing import Any, cast

from langchain_core.runnables import RunnableBinding
import pytest

from app.agents.middleware import SubagentMiddleware, SubagentStackOptions, create_middleware_stack
from app.agents.middleware.compaction import WorkspaceCompactionMiddleware
from app.agents.middleware.summarization import WorkspaceArchivingSummarizationMiddleware
from tests.helpers import BindableToolsFakeModel


@pytest.mark.unit
@pytest.mark.regression
def test_a_spawned_child_folds_and_digests_on_the_spawner_s_model() -> None:
    chat_llm = BindableToolsFakeModel(responses=[])
    stack = create_middleware_stack(chat_llm=chat_llm, subagent=SubagentStackOptions(enabled=True))
    spawner = next(mw for mw in stack if isinstance(mw, SubagentMiddleware))
    factory = spawner._spawn_middleware_factory
    assert factory is not None

    child = factory("gmail")

    summarizers = [mw for mw in child if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)]
    compactors = [mw for mw in child if isinstance(mw, WorkspaceCompactionMiddleware)]
    assert len(summarizers) == 1, "the spawned child skipped summarization"
    assert cast(RunnableBinding[Any, Any], summarizers[0].model).bound is chat_llm
    assert [c.summary_llm for c in compactors] == [chat_llm]
