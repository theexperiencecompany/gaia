"""Composio toolkit test fakes, apart from tests/helpers.py so suites that never touch user toolkits never import their repository."""

from collections.abc import Sequence

from app.db.repositories.composio_toolkits import InsertOutcome
from app.models.composio_toolkit_models import ComposioToolkitDoc
from app.models.oauth_models import OAuthIntegration


class FakeToolkitsRepository:
    def __init__(self, docs: list[ComposioToolkitDoc] | None = None) -> None:
        self.docs = {d.slug: d for d in docs or []}

    async def list_all(self) -> list[ComposioToolkitDoc]:
        return sorted(self.docs.values(), key=lambda d: d.slug)

    async def insert_if_absent(self, doc: ComposioToolkitDoc) -> InsertOutcome:
        if doc.slug in self.docs:
            return InsertOutcome(doc=self.docs[doc.slug], created=False)
        self.docs[doc.slug] = doc
        return InsertOutcome(doc=doc, created=True)

    async def delete(self, slug: str) -> bool:
        return self.docs.pop(slug, None) is not None


class FakeIntegrationRegistry:
    """Stands in for integration_repository.register_platform; records the ids each save registered."""

    def __init__(self) -> None:
        self.registered: set[str] = set()

    async def register_platform(self, integrations: Sequence[OAuthIntegration]) -> None:
        self.registered.update(i.id for i in integrations)
