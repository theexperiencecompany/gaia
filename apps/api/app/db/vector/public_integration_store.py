"""Vectors of the published marketplace integrations, searched by the marketplace and retrieve_tools."""

from collections.abc import Mapping, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.log_tags import LogTag
from app.db.pgvector import cosine_similarity
from app.db.postgresql import get_db_session
from app.embeddings.engine import active_model, embed_batch, embed_query
from app.models.integration_models import PublicIntegrationSearchHit
from app.models.vector_db_models import PublicIntegrationEmbedding
from shared.py.wide_events import VectorContext, log

COLLECTION_NAME = PublicIntegrationEmbedding.__tablename__


def public_integration_text(
    name: str, description: str, tools: Sequence[Mapping[str, str | None]]
) -> str:
    """Build the text a published integration is embedded from: its name, description and tools."""
    tools_text = " ".join(f"{t.get('name') or ''}: {t.get('description') or ''}" for t in tools)
    return f"{name}\n{description}\n{tools_text}"


async def upsert_public_integrations(
    integration_ids: Sequence[str], embeddings: Sequence[Sequence[float]]
) -> None:
    """Upsert one vector row per integration under the active model."""
    if not integration_ids:
        return
    statement = pg_insert(PublicIntegrationEmbedding).values(
        [
            {
                "integration_id": integration_id,
                "model": active_model().name,
                "embedding": list(embedding),
            }
            for integration_id, embedding in zip(integration_ids, embeddings, strict=True)
        ]
    )
    async with get_db_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    PublicIntegrationEmbedding.integration_id,
                    PublicIntegrationEmbedding.model,
                ],
                set_={"embedding": statement.excluded.embedding, "updated_at": func.now()},
            )
        )
        await session.commit()


async def index_public_integration(
    integration_id: str,
    name: str,
    description: str,
    tools: Sequence[Mapping[str, str | None]],
) -> None:
    """Embed a published integration and upsert its row; raises, so a publish never misses the marketplace."""
    log.set(vector=VectorContext(operation="upsert", collection=COLLECTION_NAME))
    try:
        embeddings = await embed_batch([public_integration_text(name, description, tools)])
        await upsert_public_integrations([integration_id], embeddings)
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Failed to index public integration",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
    log.info(f"{LogTag.VECTOR} Indexed public integration", integration_id=integration_id)


async def remove_public_integration(integration_id: str) -> None:
    """Remove an integration's vector rows under every model; a failure is logged and pruned by reindex_vectors."""
    log.set(vector=VectorContext(operation="delete", collection=COLLECTION_NAME))
    try:
        async with get_db_session() as session:
            await session.execute(
                delete(PublicIntegrationEmbedding).where(
                    PublicIntegrationEmbedding.integration_id == integration_id
                )
            )
            await session.commit()
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Failed to remove public integration",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return
    log.info(f"{LogTag.VECTOR} Removed public integration", integration_id=integration_id)


async def search_public_integrations(
    query: str, limit: int = 20
) -> list[PublicIntegrationSearchHit]:
    """Search public integrations, best first; relevance_score is cosine similarity."""
    log.set(vector=VectorContext(operation="query", collection=COLLECTION_NAME, n_results=limit))
    score = cosine_similarity(PublicIntegrationEmbedding.embedding, await embed_query(query))
    statement = (
        select(PublicIntegrationEmbedding.integration_id, score)
        .where(PublicIntegrationEmbedding.model == active_model().name)
        .order_by(score.desc())
        .limit(limit)
    )
    async with get_db_session() as session:
        rows = (await session.execute(statement)).all()
    log.set_ns("vector", result_count=len(rows))
    return [
        PublicIntegrationSearchHit(integration_id=integration_id, relevance_score=float(similarity))
        for integration_id, similarity in rows
    ]
