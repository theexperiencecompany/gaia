"""Repository for the scout_recipes table and its scout_recipe_failures rows.

One learned watch per integration tool list, shared (user_id NULL) or one user's; the key
(integration_id, tool_fingerprint, user_id) is UNIQUE with NULLs colliding, so two shared recipes
for one tool list cannot coexist. A recipe is read in one statement: its columns plus the users
whose replays failed it, as an ordered JSON subquery.
"""

from typing import ClassVar

from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Text,
    delete,
    func,
    insert,
    literal,
    literal_column,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.briefings import ScoutRecipeFailureRow, ScoutRecipeRow
from app.db.unit_of_work import unit_of_work
from app.models.scout_models import ScoutRecipeDocument, ScoutRecipeUpdate

_FAILED_USER_IDS = "failed_user_ids"
_Failure = ScoutRecipeFailureRow
#: The enclosing statement's scout_recipes.id, named outright: a child subquery in an INSERT's
#: RETURNING list is not auto-correlated.
_OUTER_RECIPE_ID: ColumnClause[str] = literal_column(f"{ScoutRecipeRow.__tablename__}.id", Text)
_KEY = (ScoutRecipeRow.integration_id, ScoutRecipeRow.tool_fingerprint, ScoutRecipeRow.user_id)


def _failed_user_ids_subquery() -> ColumnElement[object]:
    ordered = aggregate_order_by(_Failure.user_id, _Failure.updated_at, _Failure.user_id)
    return (
        select(func.jsonb_agg(ordered, type_=JSONB))
        .where(_Failure.recipe_id == _OUTER_RECIPE_ID)
        .scalar_subquery()
        .label(_FAILED_USER_IDS)
    )


class ScoutRecipesRepository(PostgresRepository[ScoutRecipeDocument, ScoutRecipeUpdate]):
    table = ScoutRecipeRow
    document_model = ScoutRecipeDocument
    update_model = ScoutRecipeUpdate
    uses_object_id = True
    composed_fields: ClassVar[frozenset[str]] = frozenset({_FAILED_USER_IDS})

    def _document_columns(self) -> list[ColumnElement[object]]:
        return [*super()._document_columns(), _failed_user_ids_subquery()]

    def _to_model(self, row: RowMapping) -> ScoutRecipeDocument:
        fields: dict[str, object] = {
            name: row[name]
            for name in ScoutRecipeDocument.model_fields
            if name not in self.composed_fields
        }
        fields[_FAILED_USER_IDS] = row[_FAILED_USER_IDS] or []
        return ScoutRecipeDocument.model_validate(fields)

    async def find_shared(
        self, integration_id: str, tool_fingerprint: str
    ) -> ScoutRecipeDocument | None:
        """Return the recipe any user of the integration's tool list may adopt, or None."""
        return await self._find_one(
            ScoutRecipeRow.integration_id == integration_id,
            ScoutRecipeRow.tool_fingerprint == tool_fingerprint,
            ScoutRecipeRow.user_id.is_(None),
        )

    async def store(self, recipe: ScoutRecipeDocument) -> ScoutRecipeDocument:
        """Store recipe on its key, replacing the one learned before and its failures; return it with its id."""
        upsert = self._insert_statement(recipe)
        statement = upsert.on_conflict_do_update(
            index_elements=list(_KEY),
            set_={
                "watch": upsert.excluded.watch,
                "learned_at": upsert.excluded.learned_at,
                "updated_at": upsert.excluded.updated_at,
            },
        ).returning(ScoutRecipeRow.id)
        async with unit_of_work():
            recipe_id = str((await self._scalars(statement))[0])
            await self._rowcount(delete(_Failure).where(_Failure.recipe_id == recipe_id))
            if recipe.failed_user_ids:
                await self._rowcount(
                    insert(_Failure).values(
                        [
                            {"recipe_id": recipe_id, "user_id": user_id}
                            for user_id in recipe.failed_user_ids
                        ]
                    )
                )
            stored = await self.get(recipe_id)
        if stored is None:
            raise RepositoryError(f"scout recipe {recipe_id} vanished mid-store")
        return stored

    async def add_failed_user(self, recipe_id: str, user_id: str) -> ScoutRecipeDocument | None:
        """Count user_id among the users whose replay failed the recipe; return it as it now stands.

        None when the recipe is gone. A user already counted is counted once.
        """
        counted = (
            pg_insert(_Failure)
            .from_select(
                ["recipe_id", "user_id"],
                select(ScoutRecipeRow.id, literal(user_id, Text)).where(
                    ScoutRecipeRow.id == recipe_id
                ),
            )
            .on_conflict_do_nothing(index_elements=[_Failure.recipe_id, _Failure.user_id])
        )
        async with unit_of_work():
            await self._rowcount(counted)
            return await self.get(recipe_id)


scout_recipes_repository = ScoutRecipesRepository()
