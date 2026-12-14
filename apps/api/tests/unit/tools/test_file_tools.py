"""Behavior tests for app.agents.tools.file_tools.

Locks: conversation-scoped semantic search (file_id filter intersection with
the conversation's own files, k=5), the no-files / out-of-scope
short-circuits, and the content construction from the different
page_wise_summary shapes (str / list / dict / None).
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.file_tools import _construct_content, search_uploaded_files
from app.db.vector.document_vectors import DocumentHit
from app.models.files_models import FileDocument

MODULE = "app.agents.tools.file_tools"


async def _search(**kwargs: Any) -> Any:
    assert isinstance(search_uploaded_files, StructuredTool)
    assert search_uploaded_files.coroutine is not None
    return await search_uploaded_files.coroutine(**kwargs)


def _config() -> dict[str, Any]:
    """Build the configurable as the executor actually sees it.

    The tool is bound to the executor, which runs on the derived
    executor_<conversation_id> thread — so thread_id names a conversation
    that owns no files, and the two ids are deliberately different here. A
    lookup that reads thread_id must not find "conv-1".
    """
    return {
        "configurable": {
            "thread_id": "executor_conv-1",
            "conversation_id": "conv-1",
            "user_id": "user-1",
        }
    }


def _file(file_id: str, summary: Any = None, description: str | None = None) -> FileDocument:
    return FileDocument(
        user_id="user-1",
        file_id=file_id,
        filename="a.pdf",
        type="application/pdf",
        size=10,
        url="https://x/a.pdf",
        description=description,
        page_wise_summary=summary,
        created_at=datetime.now(UTC),
    )


class TestGetSimilarDocuments:
    async def test_filters_by_user_and_conversation_files(self) -> None:
        hits = [DocumentHit("f1", None)]
        search = AsyncMock(return_value=hits)
        with (
            patch(f"{MODULE}.search_documents", search),
            patch(
                f"{MODULE}.file_repository.find_ids_for_conversation",
                AsyncMock(return_value=["f1", "f2"]),
            ),
        ):
            from app.agents.tools.file_tools import _get_similar_documents

            result = await _get_similar_documents("query", "conv-1", "user-1")

        assert result == hits
        search.assert_awaited_once_with("query", "user-1", ["f1", "f2"], limit=5)

    async def test_restricted_file_id_filters_further(self) -> None:
        search = AsyncMock(return_value=[])
        with (
            patch(f"{MODULE}.search_documents", search),
            patch(
                f"{MODULE}.file_repository.find_ids_for_conversation",
                AsyncMock(return_value=["f1", "f2"]),
            ),
        ):
            from app.agents.tools.file_tools import _get_similar_documents

            await _get_similar_documents("query", "conv-1", "user-1", file_id="f2")

        search.assert_awaited_once_with("query", "user-1", ["f2"], limit=5)

    async def test_no_conversation_files_returns_empty(self) -> None:
        search = AsyncMock(return_value=[])
        with (
            patch(f"{MODULE}.search_documents", search),
            patch(
                f"{MODULE}.file_repository.find_ids_for_conversation",
                AsyncMock(return_value=[]),
            ),
        ):
            from app.agents.tools.file_tools import _get_similar_documents

            assert await _get_similar_documents("query", "conv-1", "user-1") == []
        search.assert_not_called()

    async def test_file_id_outside_the_conversation_raises_with_the_valid_ids(self) -> None:
        """An unknown file id must fail loud, naming the ids it could have used, since the agent is never shown a file's real id."""
        search = AsyncMock(return_value=[])
        with (
            patch(f"{MODULE}.search_documents", search),
            patch(
                f"{MODULE}.file_repository.find_ids_for_conversation",
                AsyncMock(return_value=["f1"]),
            ),
        ):
            from app.agents.tools.file_tools import _get_similar_documents

            with pytest.raises(ValueError, match=r"No uploaded file with id 'other'.*\['f1'\]"):
                await _get_similar_documents("query", "conv-1", "user-1", file_id="other")
        search.assert_not_called()

    async def test_a_search_failure_raises(self) -> None:
        with (
            patch(f"{MODULE}.search_documents", AsyncMock(side_effect=RuntimeError("embed down"))),
            patch(
                f"{MODULE}.file_repository.find_ids_for_conversation",
                AsyncMock(return_value=["f1"]),
            ),
        ):
            from app.agents.tools.file_tools import _get_similar_documents

            with pytest.raises(RuntimeError, match="embed down"):
                await _get_similar_documents("query", "conv-1", "user-1")


class TestConstructContent:
    def test_string_summary_is_used_directly(self) -> None:
        docs = [_file("f1", summary="a whole-file summary")]
        similar = [DocumentHit("f1", None)]

        content = _construct_content(docs, similar)

        assert content == "Document ID: f1\nDescription: a whole-file summary\n\n"

    def test_list_summary_selects_the_matching_page(self) -> None:
        docs = [
            _file(
                "f1",
                summary=[
                    {"data": {"page_number": 1, "content": "page one"}},
                    {"data": {"page_number": 2, "content": "page two"}},
                ],
            )
        ]
        similar = [DocumentHit("f1", 2)]

        content = _construct_content(docs, similar)

        assert "Page Number: 2" in content
        assert "page two" in content
        assert "page one" not in content

    def test_dict_summary_reads_its_content(self) -> None:
        docs = [_file("f1", summary={"data": {"content": "dict content"}})]
        similar = [DocumentHit("f1", None)]

        content = _construct_content(docs, similar)

        assert content == "Document ID: f1\nDescription: dict content\n\n"

    def test_missing_summary_falls_back_to_description(self) -> None:
        docs = [_file("f1", summary=None, description="a short description")]
        similar = [DocumentHit("f1", None)]

        content = _construct_content(docs, similar)

        assert content == "Document ID: f1\nDescription: a short description\n\n"

    def test_similar_document_without_a_matching_file_is_skipped(self) -> None:
        docs: list[FileDocument] = []
        similar = [DocumentHit("ghost", None)]

        assert _construct_content(docs, similar) == ""


class TestConstructContentAccumulation:
    def test_two_documents_do_not_overwrite_each_other(self) -> None:
        docs = [_file("f1", description="first"), _file("f2", description="second")]
        similar = [
            DocumentHit("f1", None),
            DocumentHit("f2", None),
        ]

        content = _construct_content(docs, similar)

        assert content.index("Document ID: f1") < content.index("Document ID: f2")
        assert "first" in content and "second" in content

    def test_a_page_without_content_renders_empty(self) -> None:
        docs = [_file("f1", summary=[{"data": {"page_number": 1}}])]
        similar = [DocumentHit("f1", 1)]

        content = _construct_content(docs, similar)

        assert "Document ID: f1" in content
        assert "XX" not in content

    def test_a_dict_summary_without_content_uses_the_fallback(self) -> None:
        docs = [_file("f1", summary={"data": {"page_number": 1}})]
        similar = [DocumentHit("f1", None)]

        content = _construct_content(docs, similar)

        assert "Description not available!" in content
        assert "XX" not in content

    def test_two_string_summary_documents_do_not_overwrite_each_other(self) -> None:
        docs = [_file("f1", summary="one"), _file("f2", summary="two")]
        similar = [
            DocumentHit("f1", None),
            DocumentHit("f2", None),
        ]

        content = _construct_content(docs, similar)

        assert content.index("Document ID: f1") < content.index("Document ID: f2")
        assert "one" in content and "two" in content
        assert "XX" not in content

    def test_two_page_documents_do_not_overwrite_each_other(self) -> None:
        page = [{"data": {"page_number": 1, "content": "body"}}]
        docs = [_file("f1", summary=page), _file("f2", summary=page)]
        similar = [
            DocumentHit("f1", 1),
            DocumentHit("f2", 1),
        ]

        content = _construct_content(docs, similar)

        assert content.index("Document ID: f1") < content.index("Document ID: f2")
        assert "XX" not in content


class TestConstructContentWithoutPageNumber:
    def test_a_bad_chunk_does_not_stop_later_documents(self) -> None:
        page = [{"data": {"page_number": 1, "content": "body"}}]
        docs = [_file("f1", summary=page), _file("f2", summary=page)]
        similar = [
            DocumentHit("f1", None),
            DocumentHit("f2", 1),
        ]

        content = _construct_content(docs, similar)

        assert "Document ID: f2" in content

    def test_a_chunk_without_a_page_number_is_skipped_and_reported(self) -> None:
        docs = [_file("f1", summary=[{"data": {"page_number": 1, "content": "body"}}])]
        similar = [DocumentHit("f1", None)]

        with patch(f"{MODULE}.log") as mock_log:
            content = _construct_content(docs, similar)

        assert content == ""
        mock_log.warning.assert_called_once_with(
            "[TOOL] page summary without a page number",
            document_id="f1",
        )


class TestConstructContentMissingDocument:
    async def test_an_orphaned_hit_is_reported(self) -> None:
        similar = [DocumentHit("missing", None)]
        with patch(f"{MODULE}.log") as mock_log:
            result = _construct_content([], similar)

        assert result == ""
        message = mock_log.error.call_args.args[0]
        assert isinstance(message, str) and message.endswith("Document not found")
        assert mock_log.error.call_args.kwargs == {"document_id": "missing"}


class TestSearchUploadedFiles:
    async def test_happy_path_returns_constructed_content(self) -> None:
        docs = [_file("f1", summary="whole-file summary")]
        similar = [DocumentHit("f1", None)]
        with (
            patch(
                f"{MODULE}._get_similar_documents", AsyncMock(return_value=similar)
            ) as get_similar,
            patch(
                f"{MODULE}.file_repository.find_by_ids_for_user", AsyncMock(return_value=docs)
            ) as find,
        ):
            result = await _search(query="quarterly results", file_id=None, config=_config())

        assert "Document ID: f1" in result
        get_similar.assert_awaited_once_with(
            query="quarterly results", conversation_id="conv-1", file_id=None, user_id="user-1"
        )
        find.assert_awaited_once_with(["f1"], "user-1")

    async def test_the_tool_records_its_wide_event_context(self) -> None:
        with (
            patch(f"{MODULE}._get_similar_documents", AsyncMock(return_value=[])),
            patch(f"{MODULE}.file_repository.find_by_ids_for_user", AsyncMock(return_value=[])),
            patch(f"{MODULE}.log") as mock_log,
        ):
            await _search(query="q", config=_config())

        mock_log.set.assert_called_once_with(
            tool={"name": "search_uploaded_files", "action": "query"}
        )

    async def test_duplicate_hits_are_resolved_once(self) -> None:
        docs = [_file("f1", summary="whole-file summary")]
        similar = [
            DocumentHit("f1", None),
            DocumentHit("f1", None),
        ]
        with (
            patch(f"{MODULE}._get_similar_documents", AsyncMock(return_value=similar)),
            patch(
                f"{MODULE}.file_repository.find_by_ids_for_user",
                AsyncMock(return_value=docs),
            ) as find,
        ):
            await _search(query="q", config=_config())

        find.assert_awaited_once_with(["f1"], "user-1")

    async def test_file_id_is_forwarded_into_the_search(self) -> None:
        with (
            patch(f"{MODULE}._get_similar_documents", AsyncMock(return_value=[])) as get_similar,
            patch(f"{MODULE}.file_repository.find_by_ids_for_user", AsyncMock(return_value=[])),
        ):
            await _search(query="q", file_id="f9", config=_config())

        get_similar.assert_awaited_once_with(
            query="q", conversation_id="conv-1", file_id="f9", user_id="user-1"
        )

    def test_file_id_is_optional_in_the_tool_schema(self) -> None:
        schema = search_uploaded_files.get_input_jsonschema()

        assert "file_id" not in schema.get("required", [])

    async def test_omitting_file_id_searches_all_conversation_files(self) -> None:
        with (
            patch(f"{MODULE}._get_similar_documents", AsyncMock(return_value=[])) as get_similar,
            patch(f"{MODULE}.file_repository.find_by_ids_for_user", AsyncMock(return_value=[])),
        ):
            await _search(query="q", config=_config())

        get_similar.assert_awaited_once_with(
            query="q", conversation_id="conv-1", file_id=None, user_id="user-1"
        )

    async def test_missing_configurable_raises(self) -> None:
        with (
            patch(f"{MODULE}._get_similar_documents", AsyncMock()),
            patch(f"{MODULE}.file_repository.find_by_ids_for_user", AsyncMock()),
        ):
            with pytest.raises(ValueError, match="Configurable is not set"):
                await _search(query="q", file_id=None, config={"not_configurable": True})

    @pytest.mark.parametrize(
        "configurable",
        [
            {"conversation_id": "conv-1"},
            {"user_id": "user-1"},
        ],
    )
    async def test_a_partial_configurable_raises(self, configurable) -> None:
        with pytest.raises(ValueError, match="Configurable is not set"):
            await _search(query="q", config={"configurable": configurable})

    async def test_downstream_failure_propagates(self) -> None:
        with (
            patch(
                f"{MODULE}._get_similar_documents",
                AsyncMock(side_effect=RuntimeError("index down")),
            ),
            patch(f"{MODULE}.file_repository.find_by_ids_for_user", AsyncMock()),
        ):
            with pytest.raises(RuntimeError, match="index down"):
                await _search(query="q", file_id=None, config=_config())
