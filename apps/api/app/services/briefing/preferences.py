"""The rules a user sets in chat for how the brief reads each app, and where every brief applies them.

One owner for the rules: the learn reads hide, only and watch rules to pick its calls (a new rule
relearns the app at its next prep), the composer reads them beside the pool, and a dismiss rule
drops the open item it names from every brief until that item changes.
"""

from collections.abc import Sequence

from app.constants.briefing import TITLE_WORD
from app.constants.scouts import SCOUTS_REFRESHED_KEY
from app.db.repositories.brief_preferences import brief_preferences_repository
from app.db.repositories.scouts import scouts_repository
from app.db.unit_of_work import unit_of_work
from app.models.brief_preference_models import BriefAppPreferenceDocument, BriefPreferenceKind
from app.models.scout_models import RememberedSignal
from app.services.briefing.scouts.redis_client import scouts_redis
from app.services.briefing.scouts.tools import ScoutIntegration, scout_integrations
from app.utils.errors import AppError

#: Words that say what kind of thing an item is, never which one: "the YC application task".
_NAMING_WORDS = frozenset(
    {"the", "a", "an", "my", "task", "todo", "item", "issue", "email", "message", "ticket"}
)
#: The rules a learn reads: they change which calls answer for the app.
_LEARN_KINDS = frozenset(
    {BriefPreferenceKind.HIDE, BriefPreferenceKind.ONLY, BriefPreferenceKind.WATCH}
)


async def rules_of(user_id: str) -> list[BriefAppPreferenceDocument]:
    """Return every rule the user set for their apps."""
    return await brief_preferences_repository.list_for_user(user_id)


def learn_rules(rules: Sequence[BriefAppPreferenceDocument], integration_id: str) -> list[str]:
    """Return the rules a learn of one app follows, as the user said them, kind first."""
    return [
        f"{rule.kind.value}: {rule.rule}"
        for rule in rules
        if rule.integration_id == integration_id and rule.kind in _LEARN_KINDS
    ]


def composer_rules(rules: Sequence[BriefAppPreferenceDocument], names: dict[str, str]) -> list[str]:
    """Return every hide, only and watch rule as one line naming its app, for the composer."""
    return [
        f"{names.get(rule.integration_id, rule.integration_id)}: {rule.kind.value} {rule.rule}"
        for rule in rules
        if rule.kind in _LEARN_KINDS
    ]


def _words(text: str) -> set[str]:
    return {w for w in TITLE_WORD.findall(text.casefold()) if w not in _NAMING_WORDS}


def _dismisses(rule: BriefAppPreferenceDocument, item: RememberedSignal) -> bool:
    """Whether a dismiss rule names the item: every word the user said is in its title.

    The user names an item in their own words ("the Y Combinator application task"), not its title
    ("Submit Y Combinator application"): words that only say what kind of thing it is are skipped.
    """
    said = _words(rule.rule)
    return (
        rule.kind is BriefPreferenceKind.DISMISS
        and rule.integration_id == item.signal.integration_id
        and bool(said)
        and said <= _words(item.signal.title)
    )


def without_dismissed(
    remembered: Sequence[RememberedSignal], rules: Sequence[BriefAppPreferenceDocument]
) -> list[RememberedSignal]:
    """Drop each open item a dismiss rule names; one that changed since comes back."""
    return [
        item
        for item in remembered
        if item.previous_state is not None
        or item.previous is not None
        or not any(_dismisses(rule, item) for rule in rules)
    ]


async def retire_changed_dismissals(
    user_id: str,
    remembered: Sequence[RememberedSignal],
    rules: Sequence[BriefAppPreferenceDocument],
) -> list[BriefAppPreferenceDocument]:
    """Remove each dismiss rule whose item changed since; return the rules left.

    A dismissal holds the item as the user saw it: once it changes it is back for good, not for one read.
    """
    changed = [i for i in remembered if i.previous_state is not None or i.previous is not None]
    retired = [r for r in rules if any(_dismisses(r, item) for item in changed)]
    for rule in retired:
        if rule.id is not None:
            await brief_preferences_repository.remove(user_id, rule.id)
    return [r for r in rules if r not in retired]


def _app_named(apps: Sequence[ScoutIntegration], app: str) -> ScoutIntegration:
    wanted = app.casefold().strip()
    found = next(
        (a for a in apps if wanted in (a.name.casefold(), a.integration_id.casefold())), None
    )
    if found is None:
        raise AppError(
            message=f"no connected app is called {app}",
            why=f"the user's connected apps are {', '.join(a.name for a in apps) or 'none'}",
            fix="name one of those apps",
            status_code=404,
        )
    return found


@unit_of_work
async def set_rule(
    user_id: str, app: str, kind: BriefPreferenceKind, rule: str
) -> BriefAppPreferenceDocument:
    """Store a rule for one of the user's apps; a rule a learn reads relearns the app at its next prep."""
    integration = _app_named(await scout_integrations(user_id), app)
    stored = await brief_preferences_repository.create(
        BriefAppPreferenceDocument(
            user_id=user_id, integration_id=integration.integration_id, kind=kind, rule=rule
        )
    )
    if kind in _LEARN_KINDS:
        await _relearn(user_id, integration.integration_id)
    return stored


@unit_of_work
async def remove_rule(user_id: str, rule_id: str) -> BriefAppPreferenceDocument:
    """Remove one of the user's rules and relearn its app when a learn read it; raise when they hold none."""
    rule = next((r for r in await rules_of(user_id) if r.id == rule_id), None)
    if rule is None or not await brief_preferences_repository.remove(user_id, rule_id):
        raise AppError(
            message=f"no brief rule {rule_id}",
            why="the user holds no rule by that id",
            fix="list the rules and pass one of their ids",
            status_code=404,
        )
    if rule.kind in _LEARN_KINDS:
        await _relearn(user_id, rule.integration_id)
    return rule


async def _relearn(user_id: str, integration_id: str) -> None:
    """Relearn the app at its next read, and drop results refreshed before the rule, which ignored it."""
    await scouts_repository.delete_for(user_id, integration_id)
    await scouts_redis(
        message="the refreshed scout results could not be dropped for the new rule",
        why="Redis is unavailable",
        fix="restore Redis; the next brief runs its scouts itself",
    ).delete(SCOUTS_REFRESHED_KEY.format(user_id=user_id))
