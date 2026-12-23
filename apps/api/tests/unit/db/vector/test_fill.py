"""The user-data vector fill: what each source embeds, writes, counts and prunes."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.constants.memory import HOSTED_EMBEDDING_MODEL
from app.db.repositories.files import file_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.todos import todo_repository
from app.db.vector import fill
from app.db.vector.document_vectors import DocumentChunk
from app.embeddings.fill import PAGE, Tally
from app.models.files_models import FileDocument
from app.models.integration_models import StoredIntegrationTool
from app.models.todo_models import TodoDocument
from tests._harness.pg_session import compiled, executed, new_session, patched_session
from tests.factories import stable_object_id
from tests.helpers import last_await

_SESSION = "app.db.vector.fill.get_db_session"
REAL_PRESENT = fill._present
REAL_PRUNE = fill._prune
MODEL = HOSTED_EMBEDDING_MODEL.name
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _hosted_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fill, "active_model", lambda: HOSTED_EMBEDDING_MODEL)


@pytest.fixture
def embed(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock(side_effect=lambda texts: [[float(len(text))] for text in texts])
    monkeypatch.setattr(fill, "embed_batch", mock)
    return mock


def _stub_present(monkeypatch: pytest.MonkeyPatch, *present: set[str]) -> AsyncMock:
    mock = AsyncMock(side_effect=list(present) or [set()] * 20)
    monkeypatch.setattr(fill, "_present", mock)
    return mock


def _todo(
    todo_id: str, title: str, *, canvas: str | None = None, vfs: bool = False
) -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": stable_object_id(todo_id),
            "user_id": stable_object_id("u1"),
            "title": title,
            "canvas_content": canvas,
            "vfs_path": f"/todos/{todo_id}" if vfs else None,
            "created_at": NOW,
            "updated_at": NOW,
        }
    )


def _file(file_id: str, description: str, *, owner: str = "u1") -> FileDocument:
    return FileDocument.model_validate(
        {
            "id": f"vec-{file_id}",
            "user_id": owner,
            "file_id": file_id,
            "filename": f"{file_id}.txt",
            "type": "text/plain",
            "size": 1,
            "url": "https://example.com/f",
            "description": description,
            "created_at": NOW,
        }
    )


class TestPresent:
    async def test_asks_which_of_the_ids_already_have_a_row_under_the_active_model(self) -> None:
        result = MagicMock()
        result.scalars.return_value = iter(["a"])
        session = new_session(result)

        with patched_session(_SESSION, session):
            present = await REAL_PRESENT(fill.TODO_TABLE, ["a", "b"])

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "SELECT todo_embeddings.todo_id FROM todo_embeddings "
            "WHERE todo_embeddings.model = %(model_1)s "
            "AND todo_embeddings.todo_id IN (__[POSTCOMPILE_todo_id_1])"
        )
        assert params == {"model_1": MODEL, "todo_id_1": ["a", "b"]}
        assert present == {"a"}


class TestPrune:
    @staticmethod
    def _session(orphan_pool: list[str]) -> MagicMock:
        listing = MagicMock()
        listing.scalars.return_value = iter(orphan_pool)
        return new_session(listing, *[MagicMock() for _ in range(5)])

    async def test_a_dry_run_counts_the_orphans_and_deletes_nothing(self) -> None:
        session = self._session(["keep", "gone-1", "gone-2"])

        with patched_session(_SESSION, session):
            count = await REAL_PRUNE(fill.TODO_TABLE, {"keep"}, user_id=None, dry_run=True)

        assert count == 2
        assert len(executed(session)) == 1
        session.commit.assert_not_awaited()

    async def test_orphans_are_deleted_in_chunks_for_the_active_model_then_committed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(fill, "PRUNE_CHUNK", 2)
        session = self._session(["keep", "g1", "g2", "g3"])

        with patched_session(_SESSION, session):
            count = await REAL_PRUNE(fill.TODO_TABLE, {"keep"}, user_id=None, dry_run=False)

        assert count == 3
        _, first, second = [compiled(statement) for statement in executed(session)]
        delete_sql = (
            "DELETE FROM todo_embeddings WHERE todo_embeddings.model = %(model_1)s "
            "AND todo_embeddings.todo_id IN (__[POSTCOMPILE_todo_id_1])"
        )
        assert first == (delete_sql, {"model_1": MODEL, "todo_id_1": ["g1", "g2"]})
        assert second == (delete_sql, {"model_1": MODEL, "todo_id_1": ["g3"]})
        session.commit.assert_awaited_once()

    async def test_the_listing_is_scoped_to_the_active_model_and_a_given_user(self) -> None:
        session = self._session([])

        with patched_session(_SESSION, session):
            await REAL_PRUNE(fill.TODO_TABLE, set(), user_id="u1", dry_run=True)

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "SELECT todo_embeddings.todo_id FROM todo_embeddings "
            "WHERE todo_embeddings.model = %(model_1)s AND todo_embeddings.user_id = %(user_id_1)s"
        )
        assert params == {"model_1": MODEL, "user_id_1": "u1"}

    async def test_a_table_with_no_owner_ignores_the_user_scope(self) -> None:
        session = self._session([])

        with patched_session(_SESSION, session):
            await REAL_PRUNE(fill.INTEGRATION_TABLE, set(), user_id="u1", dry_run=True)

        sql, _ = compiled(executed(session)[0])
        assert "user_id" not in sql

    async def test_without_a_user_the_whole_table_is_listed(self) -> None:
        session = self._session([])

        with patched_session(_SESSION, session):
            await REAL_PRUNE(fill.TODO_TABLE, set(), user_id=None, dry_run=True)

        sql, _ = compiled(executed(session)[0])
        assert "user_id" not in sql


class TestTodosAndCanvases:
    async def test_missing_todo_vectors_are_embedded_from_their_content_and_written(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        have, need = (
            _todo("628b49d96dcde97a430dd4f5", "have"),
            _todo("c44474038d459e40e4714afe", "need"),
        )
        page_after = AsyncMock(side_effect=[[have, need], []])
        monkeypatch.setattr(todo_repository, "page_after", page_after)
        _present_mock = _stub_present(monkeypatch, {"628b49d96dcde97a430dd4f5"}, set())
        upsert = AsyncMock()
        monkeypatch.setattr(fill, "upsert_todo_embeddings", upsert)

        todos, canvases, todo_ids, canvas_ids = await fill._fill_todos_and_canvases(
            "u1", dry_run=False, only_missing=False
        )

        assert page_after.await_args_list[0].args == (None,)
        assert page_after.await_args_list[0].kwargs == {"limit": PAGE, "user_id": "u1"}
        assert _present_mock.await_args_list[0].args == (
            fill.TODO_TABLE,
            ["628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe"],
        )
        assert page_after.await_args_list[1].args == ("c44474038d459e40e4714afe",)
        embed.assert_awaited_once_with(["Title: need | Status: pending"])
        upsert.assert_awaited_once_with([need], [[29.0]])
        assert todos == Tally(seen=2, present=1, embed=1, embed_chars=29, written=1)
        assert canvases == Tally()
        assert (todo_ids, canvas_ids) == (
            {"628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe"},
            set(),
        )

    async def test_a_missing_only_walk_pages_the_todos_lacking_a_vector(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        need = _todo("c44474038d459e40e4714afe", "need")
        lacking = AsyncMock(side_effect=[[need], []])
        monkeypatch.setattr(todo_repository, "page_lacking_vectors", lacking)
        monkeypatch.setattr(todo_repository, "page_after", AsyncMock(side_effect=AssertionError))
        _stub_present(monkeypatch)
        monkeypatch.setattr(fill, "upsert_todo_embeddings", AsyncMock())

        todos, _, _, _ = await fill._fill_todos_and_canvases("u1", dry_run=False, only_missing=True)

        assert lacking.await_args_list[0].args == (None,)
        assert lacking.await_args_list[0].kwargs == {"limit": PAGE, "user_id": "u1", "model": MODEL}
        assert lacking.await_args_list[1].args == (need.id,)
        assert todos.written == 1

    async def test_a_dry_run_counts_what_would_be_embedded_and_writes_nothing(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            todo_repository,
            "page_after",
            AsyncMock(side_effect=[[_todo("628b49d96dcde97a430dd4f5", "x")], []]),
        )
        _stub_present(monkeypatch, set(), set())
        upsert = AsyncMock()
        monkeypatch.setattr(fill, "upsert_todo_embeddings", upsert)

        todos, _, _, _ = await fill._fill_todos_and_canvases(None, dry_run=True, only_missing=False)

        embed.assert_not_awaited()
        upsert.assert_not_awaited()
        assert (todos.embed, todos.embed_chars, todos.written) == (1, 26, 0)

    async def test_only_tracked_todos_with_canvas_text_become_canvas_rows(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = _todo("628b49d96dcde97a430dd4f5", "tracked", canvas="plan", vfs=True)
        tracked_filled = _todo("c44474038d459e40e4714afe", "filled", canvas="done", vfs=True)
        untracked = _todo("t3", "plain", canvas="ignored", vfs=False)
        empty = _todo("t4", "empty", canvas=None, vfs=True)
        monkeypatch.setattr(
            todo_repository,
            "page_after",
            AsyncMock(side_effect=[[tracked, tracked_filled, untracked, empty], []]),
        )
        present = _stub_present(
            monkeypatch,
            {
                "628b49d96dcde97a430dd4f5",
                "c44474038d459e40e4714afe",
                stable_object_id("t3"),
                stable_object_id("t4"),
            },
            {"c44474038d459e40e4714afe"},
        )
        upsert = AsyncMock()
        monkeypatch.setattr(fill, "upsert_canvas_embeddings", upsert)

        _, canvases, _, canvas_ids = await fill._fill_todos_and_canvases(
            None, dry_run=False, only_missing=False
        )

        assert present.await_args_list[1].args == (
            fill.CANVAS_TABLE,
            ["628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe"],
        )
        embed.assert_awaited_once_with(["plan"])
        (rows, vectors) = last_await(upsert).args
        assert [(row.todo_id, row.text) for row in rows] == [("628b49d96dcde97a430dd4f5", "plan")]
        assert vectors == [[4.0]]
        assert canvases == Tally(seen=2, present=1, embed=1, embed_chars=4, written=1)
        assert canvas_ids == {"628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe"}

    async def test_a_dry_run_leaves_the_canvases_unwritten(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            todo_repository,
            "page_after",
            AsyncMock(
                side_effect=[[_todo("628b49d96dcde97a430dd4f5", "x", canvas="plan", vfs=True)], []]
            ),
        )
        _stub_present(monkeypatch, {"628b49d96dcde97a430dd4f5"}, set())
        upsert = AsyncMock()
        monkeypatch.setattr(fill, "upsert_canvas_embeddings", upsert)

        _, canvases, _, _ = await fill._fill_todos_and_canvases(
            None, dry_run=True, only_missing=False
        )

        upsert.assert_not_awaited()
        assert (canvases.embed, canvases.embed_chars, canvases.written) == (1, 4, 0)

    async def test_every_count_accumulates_across_pages(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first_page = [
            _todo("628b49d96dcde97a430dd4f5", "a", canvas="cc", vfs=True),
            _todo("c44474038d459e40e4714afe", "bb", canvas="d", vfs=True),
            _todo("t3", "c"),
        ]
        second_page = [_todo("t4", "dddd", canvas="eeee", vfs=True)]
        monkeypatch.setattr(
            todo_repository, "page_after", AsyncMock(side_effect=[first_page, second_page, []])
        )
        present = _stub_present(
            monkeypatch, {"628b49d96dcde97a430dd4f5"}, {"628b49d96dcde97a430dd4f5"}, set(), set()
        )
        monkeypatch.setattr(fill, "upsert_todo_embeddings", AsyncMock())
        monkeypatch.setattr(fill, "upsert_canvas_embeddings", AsyncMock())

        todos, canvases, todo_ids, canvas_ids = await fill._fill_todos_and_canvases(
            None, dry_run=False, only_missing=False
        )

        assert [call.args for call in present.await_args_list] == [
            (
                fill.TODO_TABLE,
                ["628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe", stable_object_id("t3")],
            ),
            (fill.CANVAS_TABLE, ["628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe"]),
            (fill.TODO_TABLE, [stable_object_id("t4")]),
            (fill.CANVAS_TABLE, [stable_object_id("t4")]),
        ]
        assert todos == Tally(seen=4, present=1, embed=3, embed_chars=82, written=3)
        assert canvases == Tally(seen=3, present=1, embed=2, embed_chars=5, written=2)
        assert todo_ids == {
            "628b49d96dcde97a430dd4f5",
            "c44474038d459e40e4714afe",
            stable_object_id("t3"),
            stable_object_id("t4"),
        }
        assert canvas_ids == {
            "628b49d96dcde97a430dd4f5",
            "c44474038d459e40e4714afe",
            stable_object_id("t4"),
        }


class TestDocuments:
    async def test_a_file_missing_any_chunk_is_reindexed_whole(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        complete, partial = (
            _file("3f524cdc07a11d7c6220bdb0", "alpha"),
            _file("f2", "bravo", owner="u2"),
        )
        page_after = AsyncMock(side_effect=[[complete, partial], []])
        monkeypatch.setattr(file_repository, "page_after", page_after)
        present = _stub_present(monkeypatch, {"3f524cdc07a11d7c6220bdb0"})
        replace = AsyncMock()
        monkeypatch.setattr(fill, "replace_file_vectors", replace)

        tally, chunk_ids = await fill._fill_documents("u1", dry_run=False, only_missing=False)

        assert page_after.await_args_list[0].kwargs == {"limit": PAGE, "user_id": "u1"}
        assert page_after.await_args_list[1].args == (partial.file_id,)
        assert last_await(present).args == (fill.DOCUMENT_TABLE, ["3f524cdc07a11d7c6220bdb0", "f2"])
        embed.assert_awaited_once_with(["bravo"])
        (owner, file_id, chunks, vectors) = last_await(replace).args
        assert (owner, file_id, vectors) == ("u2", "f2", [[5.0]])
        assert chunks == [DocumentChunk("f2", "f2", None, "bravo")]
        assert tally == Tally(seen=2, present=1, embed=1, embed_chars=5, written=1)
        assert chunk_ids == {"3f524cdc07a11d7c6220bdb0", "f2"}

    async def test_a_missing_only_walk_pages_the_files_lacking_a_vector(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        need = _file("f-need", "a summary")
        lacking = AsyncMock(side_effect=[[need], []])
        monkeypatch.setattr(file_repository, "page_lacking_vectors", lacking)
        monkeypatch.setattr(file_repository, "page_after", AsyncMock(side_effect=AssertionError))
        _stub_present(monkeypatch)
        monkeypatch.setattr(fill, "replace_file_vectors", AsyncMock())

        tally, _ = await fill._fill_documents("u1", dry_run=False, only_missing=True)

        assert lacking.await_args_list[0].kwargs == {"limit": PAGE, "user_id": "u1", "model": MODEL}
        assert lacking.await_args_list[1].args == (need.file_id,)
        assert tally.written == 1

    async def test_a_dry_run_counts_the_chunks_and_writes_nothing(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            file_repository,
            "page_after",
            AsyncMock(side_effect=[[_file("3f524cdc07a11d7c6220bdb0", "alpha")], []]),
        )
        _stub_present(monkeypatch, set())
        replace = AsyncMock()
        monkeypatch.setattr(fill, "replace_file_vectors", replace)

        tally, _ = await fill._fill_documents(None, dry_run=True, only_missing=False)

        embed.assert_not_awaited()
        replace.assert_not_awaited()
        assert (tally.embed, tally.embed_chars, tally.written) == (1, 5, 0)

    async def test_every_count_accumulates_across_pages(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        page_after = AsyncMock(
            side_effect=[
                [
                    _file("3f524cdc07a11d7c6220bdb0", "a"),
                    _file("f1b", "a"),
                    _file("f2", "bb"),
                    _file("f3", "ccc"),
                ],
                [_file("f4", "dddd"), _file("f5", "eeeee")],
                [],
            ]
        )
        monkeypatch.setattr(file_repository, "page_after", page_after)
        _stub_present(monkeypatch, {"3f524cdc07a11d7c6220bdb0", "f1b"}, {"f4"})
        monkeypatch.setattr(fill, "replace_file_vectors", AsyncMock())

        tally, chunk_ids = await fill._fill_documents(None, dry_run=False, only_missing=False)

        assert page_after.await_args_list[0].args == (None,)
        assert tally == Tally(seen=6, present=3, embed=3, embed_chars=10, written=3)
        assert chunk_ids == {"3f524cdc07a11d7c6220bdb0", "f1b", "f2", "f3", "f4", "f5"}


def _integration(integration_id: str, name: str) -> SimpleNamespace:
    return SimpleNamespace(
        integration_id=integration_id,
        name=name,
        description="desc",
        tools=[StoredIntegrationTool(name="t", description="d")],
    )


class TestPublicIntegrations:
    async def test_missing_published_integrations_are_embedded_and_written(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            integration_repository,
            "list_public_custom",
            AsyncMock(return_value=[_integration("a", "Alpha"), _integration("b", "Beta")]),
        )
        present = _stub_present(monkeypatch, {"a"})
        upsert = AsyncMock()
        monkeypatch.setattr(fill, "upsert_public_integrations", upsert)

        tally, ids = await fill._fill_public_integrations(dry_run=False)

        assert last_await(present).args == (fill.INTEGRATION_TABLE, ["a", "b"])
        embed.assert_awaited_once_with(["Beta\ndesc\nt: d"])
        upsert.assert_awaited_once_with(["b"], [[14.0]])
        assert tally == Tally(seen=2, present=1, embed=1, embed_chars=14, written=1)
        assert ids == {"a", "b"}

    async def test_a_dry_run_counts_and_writes_nothing(
        self, embed: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            integration_repository,
            "list_public_custom",
            AsyncMock(return_value=[_integration("a", "Alpha")]),
        )
        _stub_present(monkeypatch, set())
        upsert = AsyncMock()
        monkeypatch.setattr(fill, "upsert_public_integrations", upsert)

        tally, _ = await fill._fill_public_integrations(dry_run=True)

        embed.assert_not_awaited()
        upsert.assert_not_awaited()
        assert (tally.embed, tally.written) == (1, 0)


class TestFillUserVectors:
    @pytest.fixture
    def steps(self, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
        todos = AsyncMock(return_value=(Tally(seen=1), Tally(seen=2), {"t"}, {"c"}))
        documents = AsyncMock(return_value=(Tally(seen=3), {"d"}))
        integrations = AsyncMock(return_value=(Tally(seen=4), {"i"}))
        prune = AsyncMock(side_effect=[10, 20, 30, 40])
        monkeypatch.setattr(fill, "_fill_todos_and_canvases", todos)
        monkeypatch.setattr(fill, "_fill_documents", documents)
        monkeypatch.setattr(fill, "_fill_public_integrations", integrations)
        monkeypatch.setattr(fill, "_prune", prune)
        return SimpleNamespace(
            todos=todos, documents=documents, integrations=integrations, prune=prune
        )

    async def test_every_source_is_filled_and_tallied_by_name(self, steps: SimpleNamespace) -> None:
        result = await fill.fill_user_vectors(apply=True)

        steps.todos.assert_awaited_once_with(None, dry_run=False, only_missing=False)
        steps.documents.assert_awaited_once_with(None, dry_run=False, only_missing=False)
        steps.integrations.assert_awaited_once_with(dry_run=False)
        steps.prune.assert_not_awaited()
        assert result.tallies == {
            fill.TODOS: Tally(seen=1),
            fill.CANVASES: Tally(seen=2),
            fill.DOCUMENTS: Tally(seen=3),
            fill.PUBLIC_INTEGRATIONS: Tally(seen=4),
        }
        assert result.orphans == {}

    async def test_without_apply_every_source_only_measures(self, steps: SimpleNamespace) -> None:
        await fill.fill_user_vectors(apply=False)

        steps.todos.assert_awaited_once_with(None, dry_run=True, only_missing=False)
        steps.documents.assert_awaited_once_with(None, dry_run=True, only_missing=False)
        steps.integrations.assert_awaited_once_with(dry_run=True)

    async def test_one_users_fill_skips_the_global_integrations(
        self, steps: SimpleNamespace
    ) -> None:
        result = await fill.fill_user_vectors(apply=True, user_id="u1")

        steps.todos.assert_awaited_once_with("u1", dry_run=False, only_missing=False)
        steps.documents.assert_awaited_once_with("u1", dry_run=False, only_missing=False)
        steps.integrations.assert_not_awaited()
        assert result.tallies[fill.PUBLIC_INTEGRATIONS] == Tally()

    async def test_pruning_reports_the_orphans_of_every_table(self, steps: SimpleNamespace) -> None:
        result = await fill.fill_user_vectors(apply=True, prune_orphans=True)

        assert [call.args for call in steps.prune.await_args_list] == [
            (fill.TODO_TABLE, {"t"}),
            (fill.CANVAS_TABLE, {"c"}),
            (fill.DOCUMENT_TABLE, {"d"}),
            (fill.INTEGRATION_TABLE, {"i"}),
        ]
        assert [call.kwargs for call in steps.prune.await_args_list] == [
            {"user_id": None, "dry_run": False},
            {"user_id": None, "dry_run": False},
            {"user_id": None, "dry_run": False},
            {"user_id": None, "dry_run": False},
        ]
        assert result.orphans == {
            fill.TODOS: 10,
            fill.CANVASES: 20,
            fill.DOCUMENTS: 30,
            fill.PUBLIC_INTEGRATIONS: 40,
        }

    async def test_a_missing_only_fill_walks_only_rows_lacking_a_vector(
        self, steps: SimpleNamespace
    ) -> None:
        await fill.fill_user_vectors(apply=True, only_missing=True)

        steps.todos.assert_awaited_once_with(None, dry_run=False, only_missing=True)
        steps.documents.assert_awaited_once_with(None, dry_run=False, only_missing=True)

    async def test_a_prune_refuses_a_missing_only_walk(self, steps: SimpleNamespace) -> None:
        with pytest.raises(
            ValueError,
            match=r"^a prune needs every source row; it cannot walk only the missing ones$",
        ):
            await fill.fill_user_vectors(apply=True, prune_orphans=True, only_missing=True)

        steps.todos.assert_not_awaited()
        steps.prune.assert_not_awaited()

    async def test_a_users_prune_is_scoped_to_them_and_leaves_integrations_alone(
        self, steps: SimpleNamespace
    ) -> None:
        result = await fill.fill_user_vectors(apply=False, user_id="u1", prune_orphans=True)

        assert [call.kwargs for call in steps.prune.await_args_list] == [
            {"user_id": "u1", "dry_run": True},
            {"user_id": "u1", "dry_run": True},
            {"user_id": "u1", "dry_run": True},
        ]
        assert fill.PUBLIC_INTEGRATIONS not in result.orphans
