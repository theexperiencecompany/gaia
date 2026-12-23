"""PostHog's copy of the llm_calls ledger: one ai:llm_call_completed per stored row.

The ledger row is the cost of record (provider-reported where the provider
reports it, the rate card only where it does not), so the event is built from
the row and nothing else. No second emitter exists for any lane: graph,
auxiliary one-shot, browser, success or error all reach PostHog only here.
"""

from app.constants.general import COMMS_AGENT_NAME
from app.constants.llm_ledger import LlmStep
from app.db.repositories.users import user_repository
from app.models.llm_call_models import LLMCallDocument
from app.services.analytics_service import AIFeature, capture
from app.services.llm_attribution import feature_for_label
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.agents import AiLlmCallCompleted
from shared.py.wide_events import log

#: The two graph tiers; any other ``agent_name`` is a per-integration subagent.
TIER_AGENT_NAMES = frozenset({COMMS_AGENT_NAME, "executor_agent"})


def llm_feature(agent_name: str, workflow_id: str | None, *, labelled: bool) -> AIFeature:
    """Return which capability a metered call served.

    A labelled call is a helper's, named by its label. For the rest, workflow_id outranks
    the agent: a subagent running inside a workflow is workflow spend.
    """
    if labelled:
        return feature_for_label(agent_name)
    if workflow_id:
        return AIFeature.WORKFLOW
    if agent_name in TIER_AGENT_NAMES:
        return AIFeature.CHAT
    named = AIFeature.for_label(agent_name)
    return AIFeature.INTEGRATION if named is AIFeature.UNATTRIBUTED else named


def capture_llm_call(row: LLMCallDocument) -> None:
    """Emit ai:llm_call_completed for one stored ledger row, keyed by the row's id.

    A row with no real user (None, or a non-ObjectId such as "system") is logged
    instead: it would land on a person no human owns. An embedding stays in the ledger alone: it
    costs a fraction of what PostHog bills for the event.
    """
    if row.step is LlmStep.EMBEDDING:
        return
    if row.user_id is None or not user_repository.is_valid_id(row.user_id):
        log.warning(
            "llm_call_unattributed",
            user_id=row.user_id,
            agent_name=row.agent_name,
            model=row.model_requested,
        )
        return

    # A fold or a digest is auxiliary but carries its agent's name, not a label.
    labelled = row.background and row.step not in (LlmStep.FOLD, LlmStep.DIGEST)
    feature = llm_feature(row.agent_name, row.workflow_id, labelled=labelled)
    if feature is AIFeature.UNATTRIBUTED:
        log.error("llm_call_unmapped_label", label=row.agent_name, model=row.model_requested)

    capture(
        UserId(row.user_id),
        AiLlmCallCompleted(
            feature=str(feature),
            job=row.job,
            step=row.step,
            agent_name=row.agent_name,
            background=row.background,
            charge_to_budget=row.charge_to_budget,
            model=row.model_requested,
            model_served=row.model_served,
            provider=row.provider,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cached_tokens=row.cached_tokens,
            cache_write_tokens=row.cache_write_tokens,
            reasoning_tokens=row.reasoning_tokens,
            total_tokens=row.input_tokens + row.output_tokens,
            cost_usd=row.cost_usd,
            cost_source=row.cost_source,
            status=row.status,
            error_family=row.error_family,
            finish_reason=row.finish_reason,
            duration_ms=row.duration_ms,
            channel=row.channel,
            generation_id=row.generation_id,
            conversation_id=row.conversation_id,
            workflow_id=row.workflow_id,
            llm_call_id=row.id,
        ),
        dedupe=Dedupe(key=row.id, occurred_at=row.created_at),
    )
