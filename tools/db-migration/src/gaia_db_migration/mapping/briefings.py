"""Briefings: briefs, each user's briefing state (with shuffle bags), scouts and their recipes."""

from collections.abc import Mapping

from app.db.repositories.briefing_state import _WIND_DOWN_COLUMNS, briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.scout_recipes import scout_recipes_repository
from app.db.repositories.scouts import scouts_repository
from app.models.briefing_state_models import BriefingStateDocument
from app.models.scout_models import ScoutRecipeDocument
from gaia_db_migration.build import Rules, Shape, collection
from gaia_db_migration.mapping.integrations import current_spelling
from gaia_db_migration.mapping.keys import INTEGRATIONS, SCOUT_RECIPES, USERS
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec, OnMissing, Quarantined, Reference, Row, TableRows

OWNED = Reference(("user_id",), USERS, OnMissing.DROP)
#: A scout's own watch, from before recipes held it (#2031).
SCOUT_WATCH_FIELDS = ("playbook", "sources", "criteria")
#: The schedule shape before daily and weekly were split (#2031).
LEGACY_SCHEDULE_KEY = "frequency"


def wind_down_cleared(document: RawDocument) -> RawDocument:
    """Store an empty wind_down (cleared, no goal question asked) as none."""
    if document.get("wind_down") == {}:
        return {**document, "wind_down": None}
    return document


def refuse_legacy_schedule(document: RawDocument) -> RawDocument:
    """Refuse the pre-#2031 schedule shape: its conversion is a decision, recorded as OPEN."""
    schedule = document.get("schedule")
    if isinstance(schedule, Mapping) and LEGACY_SCHEDULE_KEY in schedule:
        raise Quarantined("schedule: the pre-#2031 frequency shape needs converting")
    return document


def briefing_state_columns(doc: BriefingStateDocument) -> Row:
    """Return the wind_down columns, each member in its own column (the repository's own map)."""
    wind_down = None if doc.wind_down is None else doc.wind_down.model_dump()
    return {
        column: None if wind_down is None else wind_down[member]
        for column, member in _WIND_DOWN_COLUMNS.items()
    }


def shuffle_bags(doc: BriefingStateDocument, _row: Row) -> TableRows:
    return {
        "briefing_state_shuffle_bags": [
            {
                "user_id": doc.user_id,
                "bag": bag.value,
                "member_order": bag_state.order,
                "next_index": bag_state.index,
            }
            for bag, bag_state in doc.shuffle_bags.items()
        ]
    }


def scout_watch_leftovers(document: RawDocument) -> RawDocument:
    """Drop the watch fields a scout with a recipe still carries; refuse a scout whose recipe they are."""
    leftovers = [name for name in SCOUT_WATCH_FIELDS if name in document]
    if not leftovers:
        return document
    if document.get("recipe_id") is None and document.get("status") == "watching":
        raise Quarantined("watch: a pre-#2031 watching scout with no recipe needs one learned")
    return {key: value for key, value in document.items() if key not in SCOUT_WATCH_FIELDS}


def recipe_failures(doc: ScoutRecipeDocument, row: Row) -> TableRows:
    return {
        "scout_recipe_failures": [
            {"recipe_id": str(row["id"]), "user_id": user_id} for user_id in doc.failed_user_ids
        ]
    }


BRIEFING_SPECS: tuple[CollectionSpec, ...] = (
    collection("briefings", briefing_repository, Rules(references=(OWNED,))),
    collection(
        "briefing_state",
        briefing_state_repository,
        Rules(
            normalisers=(wind_down_cleared, refuse_legacy_schedule),
            references=(OWNED,),
            dropped=frozenset({"day_zero_hello.sent_at"}),
        ),
        Shape(
            doc_columns=briefing_state_columns,
            children=shuffle_bags,
            child_tables=("briefing_state_shuffle_bags",),
        ),
    ),
    collection(
        "scout_recipes",
        scout_recipes_repository,
        Rules(
            normalisers=(current_spelling,),
            references=(
                OWNED,
                Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),
                Reference(("failed_user_ids",), USERS, OnMissing.PRUNE),
            ),
        ),
        Shape(children=recipe_failures, child_tables=("scout_recipe_failures",)),
    ),
    collection(
        "scouts",
        scouts_repository,
        Rules(
            normalisers=(current_spelling, scout_watch_leftovers),
            references=(
                OWNED,
                Reference(("integration_id",), INTEGRATIONS, OnMissing.DROP),
                Reference(("recipe_id",), SCOUT_RECIPES, OnMissing.NULL),
            ),
        ),
    ),
)
