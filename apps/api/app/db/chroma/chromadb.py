from typing import cast

import chromadb
from chromadb.api import AsyncClientAPI, ClientAPI
from chromadb.config import Settings
from fastapi import Request
from langchain_chroma import Chroma

from app.config.settings import settings
from app.constants.chroma import ChromaProviderKey
from app.constants.log_tags import LogTag
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.db.chroma.noop_telemetry import NOOP_PRODUCT_TELEMETRY_IMPL
from shared.py.wide_events import log


class ChromaClient:
    """Proxy for the raw, langchain, and per-collection ChromaDB clients via lazy providers."""

    @classmethod
    async def get_client(
        cls,
        request: Request | None = None,
    ) -> AsyncClientAPI:
        """Get the ChromaDB client, raising RuntimeError if it is not available."""
        try:
            client = await providers.aget(ChromaProviderKey.CLIENT)
            if client is None:
                raise RuntimeError("ChromaDB client could not be initialized")
            # aget() is typed Any | None; "chromadb_client" is always registered
            # via init_chromadb_client(), which returns AsyncClientAPI.
            return cast(AsyncClientAPI, client)
        except Exception as e:
            log.error(
                f"{LogTag.CHROMA} Failed to get ChromaDB client",
                error=str(e),
                error_type=type(e).__name__,
            )
            raise RuntimeError("ChromaDB client not initialized") from e


@lazy_provider(
    name=ChromaProviderKey.CLIENT,
    required_keys=[
        settings.CHROMADB_HOST,
        settings.CHROMADB_PORT,
    ],
    auto_initialize=False,
    strategy=MissingKeyStrategy.WARN,
)
async def init_chromadb_client() -> AsyncClientAPI:
    """Initialize the ChromaDB async client."""
    host: str = settings.CHROMADB_HOST
    port: int = settings.CHROMADB_PORT

    # Route telemetry to a no-op client (see NoopProductTelemetry): the bundled
    # posthog telemetry is incompatible with the installed posthog and errors on
    # every collection op.
    client = await chromadb.AsyncHttpClient(
        host=host,
        port=port,
        settings=Settings(
            chroma_product_telemetry_impl=NOOP_PRODUCT_TELEMETRY_IMPL,
            chroma_telemetry_impl=NOOP_PRODUCT_TELEMETRY_IMPL,
        ),
    )

    response = await client.heartbeat()
    log.debug(f"{LogTag.CHROMA} ChromaDB heartbeat response", response=response)
    log.set(
        db={
            "connection_status": "connected",
            "backend": "chromadb",
            "host": host,
            "port": port,
        }
    )
    log.info(f"{LogTag.CHROMA} Connected to ChromaDB at", host=host, port=port)

    return client


@lazy_provider(
    name=ChromaProviderKey.CONSTRUCTOR,
    required_keys=[
        settings.CHROMADB_HOST,
        settings.CHROMADB_PORT,
    ],
    auto_initialize=False,
    strategy=MissingKeyStrategy.WARN,
)
def init_chromadb_constructor() -> ClientAPI:
    """Initialize the sync ChromaDB client for langchain, avoiding its async coroutine error."""
    log.debug(f"{LogTag.CHROMA} Initializing ChromaDB constructor client")

    host: str = settings.CHROMADB_HOST
    port: int = settings.CHROMADB_PORT

    # HttpClient, NOT Client: chromadb.Client() defaults to an in-memory
    # RustBindingsAPI that ignores chroma_server_host/port, so every write
    # through it silently never reaches the server. Telemetry off as above.
    constructor_client = chromadb.HttpClient(
        host=host,
        port=port,
        settings=Settings(
            chroma_product_telemetry_impl=NOOP_PRODUCT_TELEMETRY_IMPL,
            chroma_telemetry_impl=NOOP_PRODUCT_TELEMETRY_IMPL,
        ),
    )

    return constructor_client


@lazy_provider(
    name=ChromaProviderKey.LANGCHAIN,
    required_keys=[
        settings.CHROMADB_HOST,
        settings.CHROMADB_PORT,
    ],
    auto_initialize=False,
    strategy=MissingKeyStrategy.WARN,
)
def init_langchain_chroma() -> Chroma:
    """Initialize the default Langchain Chroma client."""
    log.debug(f"{LogTag.CHROMA} Initializing default Langchain Chroma client")

    constructor_client = providers.get(ChromaProviderKey.CONSTRUCTOR)
    if not constructor_client:
        raise RuntimeError("ChromaDB constructor client not initialized")

    langchain_chroma_client = Chroma(
        client=constructor_client,
        embedding_function=providers.get(ChromaProviderKey.EMBEDDINGS),
    )

    return langchain_chroma_client


def init_chroma() -> None:
    """Backward-compat init; prefer ChromaClient.get_client() in new code."""
    try:
        init_chromadb_client()
        init_chromadb_constructor()
        init_langchain_chroma()

    except Exception as e:
        log.error(
            f"{LogTag.CHROMA} Error in init_chroma compatibility function",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise RuntimeError(f"ChromaDB connection failed: {e}") from e
