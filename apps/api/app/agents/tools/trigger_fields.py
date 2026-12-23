"""What an app's event carries, written for the model that is about to listen for it."""

from app.models.trigger_subscription_models import OPERATORS_BY_FIELD_TYPE
from app.services.triggers.matchable_fields import MATCHABLE_TRIGGERS, get_matchable_trigger
from app.services.triggers.scope_catalog import scope_fields_for


def render_catalog(trigger_name: str) -> str:
    """Return an event's fields, what it can be narrowed to, and the tests each type takes."""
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
    return "\n".join(lines)
