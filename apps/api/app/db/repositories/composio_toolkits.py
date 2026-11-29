"""Repository for the composio_toolkits collection: toolkit definitions users added.

One document per lowercase slug, protected by a unique index on the slug. Every
user on the instance shares one definition per toolkit, so concurrent adders
converge on the first insert instead of each creating their own.
"""

from dataclasses import dataclass

from pymongo.errors import DuplicateKeyError

from app.db.repositories.base import MongoRepository
from app.models.composio_toolkit_models import ComposioToolkitDoc, ComposioToolkitUpdate


@dataclass(frozen=True)
class InsertOutcome:
    """The definition now stored under a slug, and whether this call is the one that wrote it."""

    doc: ComposioToolkitDoc
    created: bool


class ComposioToolkitsRepository(MongoRepository[ComposioToolkitDoc, ComposioToolkitUpdate]):
    collection_name = "composio_toolkits"
    document_model = ComposioToolkitDoc
    update_model = ComposioToolkitUpdate
    uses_object_id = False
    identity_field = "slug"

    async def list_all(self) -> list[ComposioToolkitDoc]:
        """Return every stored toolkit definition, ordered by slug."""
        return await self._find({}, sort=[("slug", 1)])

    async def insert_if_absent(self, doc: ComposioToolkitDoc) -> InsertOutcome:
        """Store doc unless its slug is taken; otherwise return the stored winner untouched.

        Concurrent callers converge on one definition: the unique slug index lets exactly one
        insert through, and every loser reads and returns that winner with created=False.
        """
        try:
            return InsertOutcome(doc=await self._insert(doc), created=True)
        except DuplicateKeyError:
            winner = await self.get(doc.slug)
            if winner is None:
                raise
            return InsertOutcome(doc=winner, created=False)


composio_toolkits_repository = ComposioToolkitsRepository()
