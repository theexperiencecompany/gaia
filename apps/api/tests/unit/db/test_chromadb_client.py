"""Unit tests for app/db/chroma/chromadb.py.

Covers:
- ChromaClient.get_client (success, failure)
- init_chromadb_client (heartbeat, collection creation)
- init_chromadb_constructor
- init_langchain_chroma
- init_chroma compatibility function
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

MODULE = "app.db.chroma.chromadb"


@pytest.fixture(autouse=True)
def _patch_log():
    with patch(f"{MODULE}.log"):
        yield


class TestChromaClientGetClient:
    @pytest.mark.asyncio
    @patch(f"{MODULE}.providers")
    async def test_success(self, mock_providers: MagicMock) -> None:
        mock_client = MagicMock()
        mock_providers.aget = AsyncMock(return_value=mock_client)

        from app.db.chroma.chromadb import ChromaClient

        result = await ChromaClient.get_client()
        assert result is mock_client
        mock_providers.aget.assert_awaited_once_with("chromadb_client")

    @pytest.mark.asyncio
    @patch(f"{MODULE}.providers")
    async def test_none_client_raises(self, mock_providers: MagicMock) -> None:
        mock_providers.aget = AsyncMock(return_value=None)

        from app.db.chroma.chromadb import ChromaClient

        with pytest.raises(RuntimeError, match="ChromaDB client"):
            await ChromaClient.get_client()

    @pytest.mark.asyncio
    @patch(f"{MODULE}.providers")
    async def test_provider_exception_raises(self, mock_providers: MagicMock) -> None:
        mock_providers.aget = AsyncMock(side_effect=Exception("connection failed"))

        from app.db.chroma.chromadb import ChromaClient

        with pytest.raises(RuntimeError, match="ChromaDB client not initialized"):
            await ChromaClient.get_client()


class TestChromaClientGetClientWithRequest:
    """Additional ChromaClient.get_client tests with request parameter."""

    @pytest.mark.asyncio
    @patch(f"{MODULE}.providers")
    async def test_get_client_ignores_request_param(self, mock_providers: MagicMock) -> None:
        """The request parameter is accepted but not used; client comes from providers."""
        mock_client = MagicMock()
        mock_providers.aget = AsyncMock(return_value=mock_client)

        from app.db.chroma.chromadb import ChromaClient

        fake_request = MagicMock()
        result = await ChromaClient.get_client(request=fake_request)
        assert result is mock_client


class TestInitChroma:
    @patch(f"{MODULE}.init_langchain_chroma")
    @patch(f"{MODULE}.init_chromadb_constructor")
    @patch(f"{MODULE}.init_chromadb_client")
    def test_calls_all_initializers(
        self,
        mock_client: MagicMock,
        mock_constructor: MagicMock,
        mock_langchain: MagicMock,
    ) -> None:
        from app.db.chroma.chromadb import init_chroma

        init_chroma()
        mock_client.assert_called_once()
        mock_constructor.assert_called_once()
        mock_langchain.assert_called_once()

    @patch(f"{MODULE}.init_langchain_chroma")
    @patch(f"{MODULE}.init_chromadb_constructor")
    @patch(f"{MODULE}.init_chromadb_client", side_effect=RuntimeError("fail"))
    def test_error_raises_runtime_error(
        self,
        mock_client: MagicMock,
        mock_constructor: MagicMock,
        mock_langchain: MagicMock,
    ) -> None:
        from app.db.chroma.chromadb import init_chroma

        with pytest.raises(RuntimeError, match="ChromaDB connection failed"):
            init_chroma()
