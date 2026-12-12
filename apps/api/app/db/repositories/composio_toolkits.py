"""Repository for the composio_toolkits table: toolkit definitions users added.

One row per lowercase slug (UNIQUE). Every user on the instance shares one definition per
toolkit, so concurrent adders converge on the first insert instead of each creating their own.
The definition outlives the user who added it: a deleted adder leaves created_by NULL.
"""

from dataclasses import dataclass

from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import ASCENDING, PostgresRepository
from app.db.tables.integrations import ComposioToolkitRow
from app.models.composio_toolkit_models import ComposioToolkitDoc, ComposioToolkitUpdate


@dataclass(frozen=True)
class InsertOutcome:
    """The definition now stored under a slug, and whether this call is the one that wrote it."""

    doc: ComposioToolkitDoc
    created: bool


class ComposioToolkitsRepository(PostgresRepository[ComposioToolkitDoc, ComposioToolkitUpdate]):
    table = ComposioToolkitRow
    document_model = ComposioToolkitDoc
    update_model = ComposioToolkitUpdate
    uses_object_id = True
    identity_field = "slug"

    async def list_all(self) -> list[ComposioToolkitDoc]:
        """Return every stored toolkit definition, ordered by slug."""
        return await self._find(sort=[("slug", ASCENDING)])

    async def insert_if_absent(self, doc: ComposioToolkitDoc) -> InsertOutcome:
        """Store doc unless its slug is taken; otherwise return the stored winner untouched.

        INSERT ... ON CONFLICT (slug) DO NOTHING lets exactly one of concurrent adders through;
        every other reads and returns that winner with created=False.
        """
        # pragma: no mutate start — slug is the only key a fresh id can conflict on
        statement = (
            self._insert_statement(doc)
            .on_conflict_do_nothing(index_elements=[ComposioToolkitRow.slug])
            .returning(*self._document_columns())
        )
        # pragma: no mutate end
        stored = await self._one(statement)
        if stored is not None:
            return InsertOutcome(doc=stored, created=True)
        winner = await self.get(doc.slug)
        if winner is None:
            raise RepositoryError(
                f"composio_toolkits {doc.slug} refused the insert but holds no row"
            )
        return InsertOutcome(doc=winner, created=False)


composio_toolkits_repository = ComposioToolkitsRepository()
