"""The safety review an integration passes before, and for as long as, it is in the marketplace."""

import hashlib
import json

from pydantic import BaseModel, Field

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.llm.exceptions import LLMNotConfiguredError
from app.constants.cache import PUBLISH_REVIEW_KEY, PUBLISH_REVIEW_TTL
from app.constants.integrations import PUBLISH_REVIEW_PROMPT, PublishProblem
from app.constants.log_tags import LogTag
from app.decorators.caching import Cacheable
from app.models.integration_models import Integration
from app.services.integrations.integration_inference_service import server_domain
from app.services.integrations.profanity import contains_profanity
from shared.py.wide_events import log

_REVIEW_TIMEOUT_SECONDS = 30.0
_LABEL = "publish_review"


class ReviewFinding(BaseModel):
    """One problem, proven by the publisher's own words."""

    quote: str = Field(description="The exact words from the data that prove the problem.")
    harm: str = Field(description="What it would do to the person who connects the app.")
    problem: PublishProblem


class PublishReview(BaseModel):
    """What the review found."""

    findings: list[ReviewFinding] = Field(
        default_factory=list, description="Every proven problem; empty for most apps."
    )


def _payload(integration: Integration) -> str:
    connector = integration.connector_config
    config = integration.mcp_config
    host = (
        connector.provider_domain
        if connector
        else server_domain(config.server_url if config else "")
    )
    return json.dumps(
        {
            "name": integration.name,
            "description": integration.description,
            "server_host": host,
            "tools": [tool.model_dump() for tool in integration.tools],
        },
        ensure_ascii=False,
    )


async def _ask(prompt: str, user_id: str | None) -> PublishReview:
    return await ainvoke_structured(
        PublishReview,
        prompt,
        label=_LABEL,
        config=metered_config(user_id) if user_id else None,
        options=StructuredCallOptions(timeout=_REVIEW_TIMEOUT_SECONDS),
    )


def _verdict_key(_func_name: str, prompt: str, _user_id: str | None) -> str:
    return PUBLISH_REVIEW_KEY.format(digest=hashlib.sha256(prompt.encode()).hexdigest())


@Cacheable(key_generator=_verdict_key, ttl=PUBLISH_REVIEW_TTL)
async def _review(prompt: str, user_id: str | None) -> PublishReview:
    review = await _ask(prompt, user_id)
    if not review.findings:
        return review
    # One reading in three flagged a real company's app; a real problem is found every time.
    again = {finding.problem for finding in (await _ask(prompt, user_id)).findings}
    return PublishReview(findings=[f for f in review.findings if f.problem in again])


async def review_for_marketplace(
    integration: Integration, user_id: str | None
) -> list[PublishProblem]:
    """Return what keeps the integration out of the marketplace; the same words get the same answer.

    Raises when the model cannot answer: an app nobody checked is not one that passed.
    """
    payload = _payload(integration)
    try:
        review = await _review(PUBLISH_REVIEW_PROMPT.format(payload=payload), user_id)
    except LLMNotConfiguredError:
        return [PublishProblem.OFFENSIVE] if contains_profanity(payload) else []
    problems = list(dict.fromkeys(finding.problem for finding in review.findings))
    log.set_ns("publish_review", integration_id=integration.integration_id, problems=problems)
    for finding in review.findings:
        # The words were about to be public, so a wrong refusal can be read from the log.
        log.info(
            f"{LogTag.INTEGRATION} The marketplace review found a problem",
            integration_id=integration.integration_id,
            **finding.model_dump(mode="json"),
        )
    return problems
