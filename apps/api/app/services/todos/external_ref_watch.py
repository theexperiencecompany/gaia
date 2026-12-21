"""Keep an open todo about an outside object watching that object for changes."""

from collections.abc import Sequence

from app.models.todo_models import ExternalRef
from app.models.trigger_subscription_models import SubscriptionAction, TriggerSubscription
from app.services.todos.ref_watch_spec import ref_watch
from app.services.triggers.subscription_service import (
    register_subscription,
    unregister_subscription,
)


async def watch_external_ref(
    todo_id: str, user_id: str, ref: ExternalRef, subscriptions: Sequence[TriggerSubscription]
) -> list[TriggerSubscription]:
    """Run the todo whenever ref changes, adding only the watches subscriptions lacks.

    Returns the watches it added; when one fails, the ones it added are removed again.
    """
    watch = ref_watch(ref)
    if watch is None:
        return []
    watched = {sub.trigger_name for sub in subscriptions if watch.covers(sub)}
    added: list[TriggerSubscription] = []
    try:
        for trigger_name in watch.trigger_names:
            if trigger_name in watched:
                continue
            subscription, _outcome, created = await register_subscription(
                todo_id=todo_id,
                user_id=user_id,
                trigger_name=trigger_name,
                conditions=list(watch.conditions),
                action=SubscriptionAction.EXECUTE,
                cooldown_seconds=watch.window_seconds,
                account_id=watch.account_id,
            )
            # Only rows this call stored are rolled back: a concurrent winner's
            # row is not ours to remove if a later watch fails.
            if created:
                added.append(subscription)
    except Exception:
        await release_watches(todo_id, user_id, added)
        raise
    return added


async def release_watches(
    todo_id: str, user_id: str, subscriptions: Sequence[TriggerSubscription]
) -> None:
    """Remove exactly these watches from the todo, leaving any others it had."""
    for subscription in subscriptions:
        await unregister_subscription(todo_id, user_id, subscription.id)
