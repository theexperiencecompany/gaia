"""What an app's event carries, written for the model that is about to listen for it."""

from app.models.trigger_subscription_models import OPERATORS_BY_FIELD_TYPE
from app.services.triggers.matchable_fields import MATCHABLE_TRIGGERS, get_matchable_trigger
from app.services.triggers.scope_catalog import scope_fields_for

#: How a start's event is written; the tools that take one only point here.
HOW_TO_WRITE_AN_EVENT = """Write it as the start's event, with only what it needs:
  {{"name": "{name}", "conditions": [{{"field_name": "...", "operator": "...", "value": "..."}}]}}
  conditions: tests on the fields above. Key them on what names the thing you wait for (a sender's domain, an order number), not on broad words, or it starts for nothing. match: "any" when one of them is enough, else all must hold.
  only_if: one plain sentence for what fields cannot tell: 'The reply confirms the invoice is paid or asks about it.' Keep it broad: an event the task would act on must pass.
  scope: which one it is about, by the names listed above.
  account: only this connected account, by its name; else every one.
  then: "notify" only tells the user, "complete" marks the task done; else it does the task.
  ignore_repeats: {{"same": ["<fields that name what it is about>"], "for_hours": 24}} holds off events about the same thing."""


def render_catalog(trigger_name: str) -> str:
    """Return an event's fields, what it can be narrowed to, the tests each type takes, and how to write it."""
    entry = get_matchable_trigger(trigger_name)
    if entry is None:
        available = ", ".join(sorted(MATCHABLE_TRIGGERS))
        return f"'{trigger_name}' is not an event GAIA can listen for. Events: {available}"

    lines = [f"Matchable fields for {trigger_name}:"]
    lines.extend(
        f"  {f.name} ({f.type}): {f.description}. Example: {f.example}" for f in entry.fields
    )
    scope = scope_fields_for(trigger_name)
    if scope:
        lines.append("Say which one it is about, in scope:")
        lines.extend(
            f"  {s.name} ({s.type}{', required' if s.required else ''}): {s.description}"
            for s in scope
        )
    if entry.excluded:
        lines.append("Not matchable:")
        lines.extend(f"  {name}: {reason}" for name, reason in sorted(entry.excluded.items()))
    lines.append(
        "Operators by type: "
        + "; ".join(
            f"{field_type} -> {', '.join(sorted(ops))}"
            for field_type, ops in OPERATORS_BY_FIELD_TYPE.items()
        )
    )
    lines.append(HOW_TO_WRITE_AN_EVENT.format(name=trigger_name))
    return "\n".join(lines)
