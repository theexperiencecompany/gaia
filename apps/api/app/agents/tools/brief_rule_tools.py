"""The user's rules for how the brief reads each of their apps, set by talking to GAIA."""

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.agents.tools.core.mutations import define_mutation_tool, user_id_from_config
from app.models.brief_preference_models import BriefPreferenceKind
from app.services.briefing.preferences import remove_rule, rules_of, set_rule
from shared.py.analytics.catalog.settings import AccountSettingChanged


class SetBriefRuleArgs(BaseModel):
    app: str = Field(description="The connected app the rule is about, by its name: Slack, Vercel")
    kind: BriefPreferenceKind = Field(
        description=(
            "hide: leave out what the rule names; only: read only what it names; watch: also "
            "read what it names; dismiss: an open item the user says is handled"
        )
    )
    rule: str = Field(
        min_length=1,
        description=(
            "The user's own words for it: 'deploy notifications', 'DMs', 'the Q1 budget sheet'; "
            "for dismiss, words from the item's title: 'Y Combinator application'"
        ),
    )


class RemoveBriefRuleArgs(BaseModel):
    rule_id: str = Field(description="The rule's id, from list_brief_rules")


async def _set(user_id: str, *, app: str, kind: BriefPreferenceKind, rule: str) -> str:
    stored = await set_rule(user_id, app, kind, rule)
    return f"Brief rule saved for {app} ({stored.kind.value}: {stored.rule}); id {stored.id}."


async def _remove(user_id: str, *, rule_id: str) -> str:
    removed = await remove_rule(user_id, rule_id)
    return f"Brief rule removed ({removed.kind.value}: {removed.rule})."


set_brief_rule = define_mutation_tool(
    name="set_brief_rule",
    area="briefing",
    description=(
        "Save how the daily brief reads one of the user's apps, from their own words: 'stop "
        "showing Vercel deploys' (hide), 'only DMs from Slack' (only), 'watch the Q1 sheet' "
        "(watch), or 'I've handled the YC application' (dismiss: never shown again unless it "
        "changes). Applied to every brief from the next one."
    ),
    args_model=SetBriefRuleArgs,
    apply=_set,
    event=AccountSettingChanged(area="brief_app_rules"),
)

remove_brief_rule = define_mutation_tool(
    name="remove_brief_rule",
    area="briefing",
    description="Remove one of the user's brief rules by its id, when they ask to undo it.",
    args_model=RemoveBriefRuleArgs,
    apply=_remove,
    event=AccountSettingChanged(area="brief_app_rules"),
)


@tool(
    "list_brief_rules",
    description="List the rules the user set for how the daily brief reads their apps, with ids.",
)
async def list_brief_rules(config: RunnableConfig) -> str:
    user_id = user_id_from_config(config)
    if not user_id:
        return "Error: user authentication required."
    rules = await rules_of(user_id)
    if not rules:
        return "No brief rules set."
    return "\n".join(f"- {r.id}: {r.integration_id} {r.kind.value}: {r.rule}" for r in rules)


tools = [set_brief_rule, remove_brief_rule, list_brief_rules]
