"""Unit tests for app.db.vector.todo_vectors."""

from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.vector.todo_vectors import (
    TodoSearchFilters,
    create_todo_content_for_embedding,
    delete_todo_embedding,
    hybrid_search_todos,
    semantic_search_todos,
    store_todo_embedding,
)
from app.models.todo_models import Priority, TodoDocument, TodoResponse
from shared.py.ids import new_object_id

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

USER_ID = "507f1f77bcf86cd799439011"
TODO_ID = "507f1f77bcf86cd799439099"
NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


def _make_todo_data(**overrides: Any) -> TodoDocument:
    """Build a realistic TodoDocument, merging *overrides* on top of defaults."""
    base: dict[str, Any] = {
        "user_id": USER_ID,
        "title": "Buy groceries",
        "description": "Milk, eggs, bread",
        "labels": ["shopping", "personal"],
        "priority": "high",
        "completed": False,
        "project_id": "proj_123",
        "subtasks": [
            {"title": "Get milk", "completed": False},
            {"title": "Get eggs", "completed": True},
        ],
        "due_date": NOW,
        "created_at": NOW,
        "updated_at": NOW,
    }
    base.update(overrides)
    return TodoDocument.model_validate(base)


def _make_todo_response(**overrides: Any) -> TodoResponse:
    """Build a TodoResponse for use in mock return values."""
    base: dict[str, Any] = {
        "id": TODO_ID,
        "user_id": USER_ID,
        "title": "Buy groceries",
        "description": "Milk, eggs, bread",
        "labels": ["shopping"],
        "priority": Priority.HIGH,
        "completed": False,
        "subtasks": [],
        "created_at": NOW,
        "updated_at": NOW,
    }
    base.update(overrides)
    return TodoResponse(**base)


# ===========================================================================
# create_todo_content_for_embedding
# ===========================================================================


class TestCreateTodoContentForEmbedding:
    """Pure-function tests — no mocking required."""

    def test_all_fields_present(self) -> None:
        todo = _make_todo_data()
        result = create_todo_content_for_embedding(todo)

        assert "Title: Buy groceries" in result
        assert "Description: Milk, eggs, bread" in result
        assert "Labels: shopping, personal" in result
        assert "Priority: high" in result
        assert "Project ID: proj_123" in result
        assert "Status: pending" in result
        assert "Subtasks: Get milk, Get eggs" in result
        # Parts are separated by " | "
        assert result.count(" | ") == 6

    def test_empty_or_missing_fields_only_present_fields_included(self) -> None:
        todo = _make_todo_data(
            description=None,
            labels=[],
            priority="none",
            project_id=None,
            subtasks=[],
        )
        result = create_todo_content_for_embedding(todo)

        assert "Title: Buy groceries" in result
        assert "Status: pending" in result
        # Absent fields must NOT appear
        assert "Description" not in result
        assert "Labels" not in result
        assert "Priority" not in result
        assert "Project ID" not in result
        assert "Subtasks" not in result

    def test_priority_none_excluded(self) -> None:
        todo = _make_todo_data(priority="none")
        result = create_todo_content_for_embedding(todo)
        assert "Priority" not in result

    def test_priority_present_when_not_none(self) -> None:
        for prio in ("high", "medium", "low"):
            todo = _make_todo_data(priority=prio)
            result = create_todo_content_for_embedding(todo)
            assert f"Priority: {prio}" in result

    def test_with_subtasks(self) -> None:
        todo = _make_todo_data(
            subtasks=[
                {"title": "A", "completed": False},
                {"title": "B", "completed": True},
                {"title": "", "completed": False},  # empty title — filtered out
            ]
        )
        result = create_todo_content_for_embedding(todo)
        assert "Subtasks: A, B" in result

    def test_subtasks_without_titles_excluded(self) -> None:
        todo = _make_todo_data(subtasks=[{"title": "", "completed": False}])
        result = create_todo_content_for_embedding(todo)
        assert "Subtasks" not in result

    def test_completed_todo_status(self) -> None:
        todo = _make_todo_data(completed=True)
        result = create_todo_content_for_embedding(todo)
        assert "Status: completed" in result

    def test_empty_todo_minimal_output(self) -> None:
        """A bare todo (title only) still produces the status line, and nothing else."""
        result = create_todo_content_for_embedding(TodoDocument(user_id=USER_ID, title=""))
        assert result == "Status: pending"

    def test_empty_title_string_excluded(self) -> None:
        todo = _make_todo_data(title="")
        result = create_todo_content_for_embedding(todo)
        assert "Title" not in result

    def test_empty_description_string_excluded(self) -> None:
        todo = _make_todo_data(description="")
        result = create_todo_content_for_embedding(todo)
        assert "Description" not in result

    def test_labels_empty_list_excluded(self) -> None:
        todo = _make_todo_data(labels=[])
        result = create_todo_content_for_embedding(todo)
        assert "Labels" not in result


# ===========================================================================
# store_todo_embedding / delete_todo_embedding
# ===========================================================================

MODULE = "app.db.vector.todo_vectors"


class TestStoreTodoEmbedding:
    async def test_embeds_the_todo_text_and_upserts_its_row(self) -> None:
        todo = _make_todo_data(id=TODO_ID)
        with (
            patch(f"{MODULE}.embed_batch", AsyncMock(return_value=[[0.1, 0.2]])) as embed,
            patch(f"{MODULE}.upsert_todo_embeddings", AsyncMock()) as upsert,
        ):
            assert await store_todo_embedding(todo) is True

        embed.assert_awaited_once_with([create_todo_content_for_embedding(todo)])
        upsert.assert_awaited_once_with([todo], [[0.1, 0.2]])

    async def test_embed_failure_returns_false_and_writes_nothing(self) -> None:
        with (
            patch(f"{MODULE}.embed_batch", AsyncMock(side_effect=RuntimeError("embed down"))),
            patch(f"{MODULE}.upsert_todo_embeddings", AsyncMock()) as upsert,
        ):
            assert await store_todo_embedding(_make_todo_data(id=TODO_ID)) is False

        upsert.assert_not_awaited()

    async def test_database_failure_returns_false(self) -> None:
        with (
            patch(f"{MODULE}.embed_batch", AsyncMock(return_value=[[0.1]])),
            patch(f"{MODULE}.upsert_todo_embeddings", AsyncMock(side_effect=RuntimeError("pg"))),
        ):
            assert await store_todo_embedding(_make_todo_data(id=TODO_ID)) is False


class TestDeleteTodoEmbedding:
    async def test_success_returns_true(self) -> None:
        session = MagicMock()
        session.execute = AsyncMock()
        session.commit = AsyncMock()
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=session)
        context.__aexit__ = AsyncMock(return_value=False)
        with patch(f"{MODULE}.get_db_session", return_value=context):
            assert await delete_todo_embedding(TODO_ID) is True

        (statement,) = session.execute.await_args.args
        compiled = statement.compile()
        assert str(compiled) == (
            "DELETE FROM todo_embeddings WHERE todo_embeddings.todo_id = :todo_id_1"
        )
        assert compiled.params == {"todo_id_1": TODO_ID}
        session.commit.assert_awaited_once()

    async def test_database_failure_returns_false(self) -> None:
        with patch(f"{MODULE}.get_db_session", side_effect=RuntimeError("pg down")):
            assert await delete_todo_embedding(TODO_ID) is False


# ===========================================================================
# semantic_search_todos
# ===========================================================================


class TestSemanticSearchTodos:
    @pytest.fixture(autouse=True)
    def _patch_deps(self) -> Generator[None, None, None]:
        with (
            patch(f"{MODULE}._nearest_todo_ids", new_callable=AsyncMock) as nearest,
            patch(f"{MODULE}.todo_repository", new_callable=MagicMock) as repo,
        ):
            self.nearest = nearest
            self.mock_repo = repo
            repo.get = AsyncMock(return_value=None)
            yield

    def _todo_doc(self, todo_id: str, **overrides: object) -> TodoDocument:
        return TodoDocument.model_validate(
            {
                "id": todo_id,
                "user_id": USER_ID,
                "title": "Test",
                "priority": "none",
                "completed": False,
                "created_at": NOW,
                "updated_at": NOW,
                **overrides,
            }
        )

    async def test_returns_the_matched_todos_in_rank_order(self) -> None:
        first, second = new_object_id(), new_object_id()
        self.nearest.return_value = [first, second]
        docs = {
            first: self._todo_doc(first, title="First"),
            second: self._todo_doc(second, title="Second"),
        }
        self.mock_repo.get = AsyncMock(side_effect=lambda todo_id, user_id: docs[todo_id])

        results = await semantic_search_todos("query", USER_ID)

        assert [r.title for r in results] == ["First", "Second"]
        assert all(isinstance(r, TodoResponse) for r in results)
        assert [call.args for call in self.mock_repo.get.await_args_list] == [(first,), (second,)]
        assert {call.kwargs["user_id"] for call in self.mock_repo.get.await_args_list} == {USER_ID}

    async def test_no_matches_returns_empty_list(self) -> None:
        self.nearest.return_value = []
        assert await semantic_search_todos("nonexistent", USER_ID) == []

    async def test_a_match_missing_from_the_repository_is_skipped(self) -> None:
        self.nearest.return_value = [new_object_id()]
        self.mock_repo.get = AsyncMock(return_value=None)
        assert await semantic_search_todos("query", USER_ID) == []

    async def test_user_filters_and_top_k_reach_the_vector_query(self) -> None:
        self.nearest.return_value = []
        filters = TodoSearchFilters(completed=False, priority="high", project_id="proj_1")

        await semantic_search_todos("query", USER_ID, top_k=7, filters=filters)

        self.nearest.assert_awaited_once_with("query", USER_ID, 7, filters)

    async def test_a_search_failure_raises_instead_of_falling_back(self) -> None:
        self.nearest.side_effect = RuntimeError("embed down")

        with pytest.raises(RuntimeError, match="embed down"):
            await semantic_search_todos("query", USER_ID)


# ===========================================================================
# hybrid_search_todos
# ===========================================================================


class TestHybridSearchTodos:
    @pytest.fixture(autouse=True)
    def _patch_log(self) -> Generator[None, None, None]:
        patcher = patch("app.db.vector.todo_vectors.log", new_callable=MagicMock)
        self.mock_log = patcher.start()
        yield
        patcher.stop()

    async def test_both_searches_return_results_combined_and_ranked(self) -> None:
        sem_todo = _make_todo_response(id="sem_1", title="Semantic match")
        trad_todo = _make_todo_response(id="trad_1", title="Traditional match")

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[sem_todo],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[trad_todo],
            ),
        ):
            results = await hybrid_search_todos("query", USER_ID)
            assert len(results) == 2
            result_ids = [r.id for r in results]
            assert "sem_1" in result_ids
            assert "trad_1" in result_ids

    async def test_semantic_only_weighted_by_semantic_weight(self) -> None:
        sem_todo = _make_todo_response(id="sem_1", title="Semantic")

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[sem_todo],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            results = await hybrid_search_todos("query", USER_ID, semantic_weight=0.9)
            assert len(results) == 1
            assert results[0].id == "sem_1"

    async def test_traditional_only(self) -> None:
        trad_todo = _make_todo_response(id="trad_1", title="Traditional")

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[trad_todo],
            ),
        ):
            results = await hybrid_search_todos("query", USER_ID)
            assert len(results) == 1
            assert results[0].id == "trad_1"

    async def test_duplicate_todos_across_searches_deduplicated(self) -> None:
        shared_todo = _make_todo_response(id="shared_1", title="Both methods found")

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[shared_todo],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[shared_todo],
            ),
        ):
            results = await hybrid_search_todos("query", USER_ID)
            assert len(results) == 1
            assert results[0].id == "shared_1"

    async def test_semantic_results_ranked_higher_with_default_weight(self) -> None:
        """Default semantic_weight=0.7 means semantic results score higher."""
        sem_todo = _make_todo_response(id="sem", title="Semantic")
        trad_todo = _make_todo_response(id="trad", title="Traditional")

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[sem_todo],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[trad_todo],
            ),
        ):
            # semantic_weight=0.7 (default)
            results = await hybrid_search_todos("query", USER_ID)
            assert results[0].id == "sem"

    async def test_a_failing_traditional_search_raises(self) -> None:
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[_make_todo_response(id="sem_1")],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                side_effect=RuntimeError("search service down"),
            ),
            pytest.raises(RuntimeError, match="search service down"),
        ):
            await hybrid_search_todos("query", USER_ID)

    async def test_a_failing_semantic_search_raises(self) -> None:
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                side_effect=RuntimeError("embed down"),
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
            pytest.raises(RuntimeError, match="embed down"),
        ):
            await hybrid_search_todos("query", USER_ID)

    async def test_filters_applied_to_traditional_results(self) -> None:
        completed_todo = _make_todo_response(
            id="t1", title="Done", completed=True, priority=Priority.HIGH
        )
        pending_todo = _make_todo_response(
            id="t2", title="Pending", completed=False, priority=Priority.LOW
        )

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[completed_todo, pending_todo],
            ),
        ):
            results = await hybrid_search_todos(
                "query", USER_ID, filters=TodoSearchFilters(completed=True)
            )
            result_ids = [r.id for r in results]
            assert "t1" in result_ids
            assert "t2" not in result_ids

    async def test_priority_filter_applied_to_traditional(self) -> None:
        high_todo = _make_todo_response(id="h1", priority=Priority.HIGH)
        low_todo = _make_todo_response(id="l1", priority=Priority.LOW)

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[high_todo, low_todo],
            ),
        ):
            results = await hybrid_search_todos(
                "query", USER_ID, filters=TodoSearchFilters(priority=Priority.HIGH)
            )
            assert all(r.priority == Priority.HIGH for r in results)
            assert [r.id for r in results] == ["h1"]

    async def test_project_id_filter_applied_to_traditional(self) -> None:
        t1 = _make_todo_response(id="t1", project_id="proj_1")
        t2 = _make_todo_response(id="t2", project_id="proj_2")

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[t1, t2],
            ),
        ):
            results = await hybrid_search_todos(
                "query", USER_ID, filters=TodoSearchFilters(project_id="proj_1")
            )
            assert len(results) == 1
            assert results[0].id == "t1"

    async def test_top_k_limits_combined_results(self) -> None:
        todos = [_make_todo_response(id=f"t{i}") for i in range(5)]

        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=todos[:3],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=todos[3:],
            ),
        ):
            results = await hybrid_search_todos("query", USER_ID, top_k=3)
            assert len(results) <= 3

    async def test_empty_results_from_both_returns_empty(self) -> None:
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            results = await hybrid_search_todos("query", USER_ID)
            assert results == []


class TestHybridSearchWiring:
    @pytest.fixture(autouse=True)
    def _patch_log(self) -> Generator[None, None, None]:
        with patch("app.db.vector.todo_vectors.log", new_callable=MagicMock):
            yield

    async def test_both_searches_get_the_query_user_and_limits(self) -> None:
        filters = TodoSearchFilters(completed=False)
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ) as semantic,
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[],
            ) as traditional,
        ):
            await hybrid_search_todos("the query", USER_ID, top_k=4, filters=filters)

        semantic.assert_awaited_once_with(
            query="the query", user_id=USER_ID, top_k=4, filters=filters
        )
        traditional.assert_awaited_once_with("the query", USER_ID)

    async def test_the_two_rankings_are_blended_by_position_and_weight(self) -> None:
        semantic = [_make_todo_response(id="s1"), _make_todo_response(id="s2")]
        traditional = [_make_todo_response(id="t1"), _make_todo_response(id="t2")]
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=semantic,
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=traditional,
            ),
        ):
            results = await hybrid_search_todos("q", USER_ID, semantic_weight=0.6)

        assert [todo.id for todo in results] == ["s1", "t1", "s2", "t2"]

    async def test_a_todo_in_both_rankings_adds_both_scores(self) -> None:
        shared = _make_todo_response(id="shared")
        semantic_only = _make_todo_response(id="s1")
        traditional_only = _make_todo_response(id="t1")
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=[shared, semantic_only],
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=[traditional_only, shared],
            ),
        ):
            results = await hybrid_search_todos("q", USER_ID, semantic_weight=0.5)

        assert [todo.id for todo in results] == ["shared", "t1", "s1"]

    async def test_only_the_first_top_k_of_each_ranking_is_scored(self) -> None:
        shared = _make_todo_response(id="shared")
        semantic = [_make_todo_response(id="s1"), _make_todo_response(id="s2"), shared]
        traditional = [shared, _make_todo_response(id="t1")]
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=semantic,
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=traditional,
            ),
        ):
            results = await hybrid_search_todos("q", USER_ID, top_k=2, semantic_weight=0.5)

        assert [todo.id for todo in results] == ["s1", "shared"]

    async def test_a_traditional_match_past_top_k_adds_nothing_to_a_semantic_one(self) -> None:
        shared = _make_todo_response(id="shared")
        semantic = [shared, _make_todo_response(id="s1")]
        traditional = [_make_todo_response(id="t1"), _make_todo_response(id="t2"), shared]
        with (
            patch(
                "app.db.vector.todo_vectors.semantic_search_todos",
                new_callable=AsyncMock,
                return_value=semantic,
            ),
            patch(
                "app.services.todos.todo_service.search_todos",
                new_callable=AsyncMock,
                return_value=traditional,
            ),
        ):
            results = await hybrid_search_todos("q", USER_ID, top_k=2, semantic_weight=0.3)

        assert [todo.id for todo in results] == ["t1", "t2"]
