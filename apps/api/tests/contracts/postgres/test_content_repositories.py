"""The content repositories on real Postgres: uploaded files, OpenUI artifacts, support requests, URL metadata."""

from __future__ import annotations

from datetime import UTC, datetime
import uuid

import pytest
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.db.repositories.files import FilesRepository
from app.db.repositories.openui_artifacts import OpenUIArtifactsRepository
from app.db.repositories.search_urls import SearchUrlsRepository
from app.db.repositories.support_requests import SupportRequestsRepository
from app.db.tables.vectors import DocumentEmbedding
from app.models.files_models import FileDocument, FileUpdate
from app.models.openui_artifact_models import ArtifactKind, OpenUIArtifact
from app.models.search_models import SearchUrlDocument
from app.models.support_models import (
    SupportAttachment,
    SupportRequestDocument,
    SupportRequestStatus,
    SupportRequestType,
    SupportRequestUpdate,
)

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
#: A conversation of OTHER's: a row can only name a conversation its own user owns.
OTHER_CONVERSATION = "conv-other"
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
#: The conversations the files and artifacts below name, which their foreign keys need.
CONVERSATIONS = ("conv-1", "conv-2")
_MODEL = "test-model"
SUMMARY = [{"data": {"page_number": 1, "content": "p1"}, "summary": "s1"}]

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture(autouse=True)
async def _owners(make_user: MakeUser, pg_engine: AsyncEngine) -> None:
    for user in (USER, OTHER):
        await make_user(user)
    for conversation_id in CONVERSATIONS:
        await ensure_postgres_conversation(pg_engine, conversation_id, USER)
    await ensure_postgres_conversation(pg_engine, OTHER_CONVERSATION, OTHER)


async def _scalar(engine: AsyncEngine, sql: str) -> object:
    async with engine.begin() as connection:
        return (await connection.execute(text(sql))).scalar_one()


def _file(**overrides: object) -> FileDocument:
    data: dict[str, object] = {
        "file_id": uuid.uuid4().hex,
        "user_id": USER,
        "filename": "report.pdf",
        "type": "application/pdf",
        "size": 1024,
        "url": "https://cdn.example/report.pdf",
        "public_id": f"file_{uuid.uuid4().hex}",
        "description": "a report",
        "created_at": NOW,
    }
    data.update(overrides)
    return FileDocument.model_validate(data)


class TestFiles:
    @pytest.fixture
    def repo(self) -> FilesRepository:
        return FilesRepository()

    async def test_a_file_reads_back_by_file_id_for_its_owner_only(self, repo):
        created = await repo.create(_file(page_wise_summary=SUMMARY))

        assert await repo.get_by_file_id(created.file_id, USER) == created
        assert created.page_wise_summary == SUMMARY
        assert await repo.get_by_file_id(created.file_id, OTHER) is None

    async def test_urls_for_user_are_the_places_their_own_files_are_stored(self, repo):
        for name, owner in (("a", USER), ("b", USER), ("c", OTHER)):
            await repo.create(_file(url=f"https://cdn.example/{name}.pdf", user_id=owner))

        found = await repo.urls_for_user(USER)

        assert sorted(found) == ["https://cdn.example/a.pdf", "https://cdn.example/b.pdf"]

    async def test_urls_in_conversations_are_those_chats_own_uploads(self, repo, pg_engine):
        for name, chat, owner in (
            ("a", "c-1", USER),
            ("b", "c-2", USER),
            ("c", "c-3", USER),
            ("d", None, USER),
            ("e", "c-4", OTHER),
        ):
            if chat:
                await ensure_postgres_conversation(pg_engine, chat, owner)
            await repo.create(
                _file(url=f"https://cdn.example/{name}", user_id=owner, conversation_id=chat)
            )

        found = await repo.urls_in_conversations(USER, ["c-1", "c-2", "c-4"])

        assert sorted(found) == ["https://cdn.example/a", "https://cdn.example/b"]
        assert await repo.urls_in_conversations(USER, []) == []

    async def test_find_by_ids_for_user_filters_and_scopes(self, repo):
        mine = [(await repo.create(_file())).file_id for _ in range(2)]
        theirs = (await repo.create(_file(user_id=OTHER))).file_id
        await repo.create(_file())

        found = await repo.find_by_ids_for_user([*mine, theirs], USER)

        assert sorted(d.file_id for d in found) == sorted(mine)
        assert await repo.find_by_ids_for_user([], USER) == []

    async def test_a_conversation_sees_its_own_files_and_the_unscoped_legacy_ones(self, repo):
        here = (await repo.create(_file(conversation_id="conv-1"))).file_id
        legacy = (await repo.create(_file())).file_id
        await repo.create(_file(conversation_id="conv-2"))
        await repo.create(_file(user_id=OTHER, conversation_id=OTHER_CONVERSATION))
        await repo.create(_file(user_id=OTHER))

        assert sorted(await repo.find_ids_for_conversation("conv-1", USER)) == sorted(
            [here, legacy]
        )
        assert [d.file_id for d in await repo.find_for_conversation("conv-1", USER)] == [here]

    async def test_a_metadata_update_sets_only_its_fields_and_stamps(self, repo, pg_engine):
        created = await repo.create(_file(filename="old.pdf"))

        attached = await repo.apply_metadata_update(
            created.file_id,
            user_id=USER,
            update=FileUpdate(conversation_id="conv-1", sandbox_path="/workspace/report.pdf"),
        )
        renamed = await repo.apply_metadata_update(
            created.file_id, user_id=USER, update=FileUpdate(filename="new.pdf")
        )

        assert attached is not None and renamed is not None
        assert (renamed.filename, renamed.conversation_id, renamed.sandbox_path) == (
            "new.pdf",
            "conv-1",
            "/workspace/report.pdf",
        )
        assert renamed.description == "a report"
        assert renamed.updated_at is not None and created.updated_at is not None
        assert renamed.updated_at >= created.updated_at

    async def test_an_empty_update_still_stamps_and_a_foreign_one_is_refused(self, repo):
        created = await repo.create(_file())

        bumped = await repo.apply_metadata_update(
            created.file_id, user_id=USER, update=FileUpdate()
        )

        assert bumped is not None and bumped.filename == created.filename
        assert (
            await repo.apply_metadata_update(
                created.file_id, user_id=OTHER, update=FileUpdate(filename="x")
            )
            is None
        )

    async def test_a_metadata_update_patches_only_the_named_file(self, repo):
        target, bystander = await repo.create(_file()), await repo.create(_file())

        await repo.apply_metadata_update(
            target.file_id, user_id=USER, update=FileUpdate(filename="renamed.pdf")
        )

        untouched = await repo.get_by_file_id(bystander.file_id, USER)
        assert untouched is not None and untouched.filename == "report.pdf"

    async def test_a_summary_cleared_to_none_is_sql_null(self, repo, pg_engine):
        created = await repo.create(_file(page_wise_summary="whole summary"))

        await repo.apply_metadata_update(
            created.file_id, user_id=USER, update=FileUpdate(page_wise_summary=None)
        )

        assert await _scalar(pg_engine, "SELECT page_wise_summary IS NULL FROM files") is True

    async def test_page_lacking_vectors_reads_summarized_files_with_no_vector(
        self, repo, pg_engine
    ):
        bare = await repo.create(_file())
        paged = await repo.create(_file(description=None, page_wise_summary={"summary": "p"}))
        embedded = await repo.create(_file())
        other_model = await repo.create(_file())
        await repo.create(_file(description=None))
        await repo.create(_file(user_id=OTHER))
        for file, model in ((embedded, _MODEL), (other_model, "another-model")):
            async with pg_engine.begin() as connection:
                await connection.execute(
                    insert(DocumentEmbedding).values(
                        id=file.file_id,
                        model=model,
                        user_id=USER,
                        file_id=file.file_id,
                        embedding=[1.0],
                    )
                )

        page = await repo.page_lacking_vectors(None, limit=10, user_id=USER, model=_MODEL)
        first = await repo.page_lacking_vectors(None, limit=1, user_id=USER, model=_MODEL)
        rest = await repo.page_lacking_vectors(
            first[0].file_id, limit=10, user_id=USER, model=_MODEL
        )

        expected = sorted([bare.file_id, paged.file_id, other_model.file_id])
        assert [f.file_id for f in page] == expected
        assert [f.file_id for f in first + rest] == expected

    async def test_delete_by_file_id_is_scoped(self, repo):
        created = await repo.create(_file())

        assert await repo.delete_by_file_id(created.file_id, OTHER) is False
        assert await repo.delete_by_file_id(created.file_id, USER) is True
        assert await repo.get_by_file_id(created.file_id, USER) is None


async def _artifact(
    repo: OpenUIArtifactsRepository, user_id: str, conversation_id: str | None
) -> str:
    artifact = await repo.create(
        OpenUIArtifact(
            user_id=user_id,
            conversation_id=conversation_id,
            kind=ArtifactKind.REPORT,
            title="Q3",
            program="root = Report()",
            brief_hash="b",
            model="m",
        )
    )
    return artifact.id


async def test_a_conversations_artifacts_are_found_for_their_owner_only(pg_engine):
    repo = OpenUIArtifactsRepository()
    mine = [await _artifact(repo, USER, "conv-1"), await _artifact(repo, USER, "conv-1")]
    for user_id, conversation_id in ((USER, "conv-2"), (USER, None), (OTHER, OTHER_CONVERSATION)):
        await _artifact(repo, user_id, conversation_id)

    assert sorted(await repo.ids_in_conversation(USER, "conv-1")) == sorted(mine)
    assert await repo.ids_in_conversation(OTHER, "conv-1") == []
    assert await _scalar(pg_engine, "SELECT count(*) FROM artifacts") == 5


def _request(**overrides: object) -> SupportRequestDocument:
    data: dict[str, object] = {
        "id": str(uuid.uuid4()),
        "user_id": USER,
        "ticket_id": f"GAIA-{uuid.uuid4().hex[:8]}",
        "user_email": "u@example.com",
        "type": SupportRequestType.SUPPORT,
        "title": "Help",
        "description": "Something is broken",
        "created_at": NOW,
    }
    data.update(overrides)
    return SupportRequestDocument.model_validate(data)


class TestSupportRequests:
    @pytest.fixture
    def repo(self) -> SupportRequestsRepository:
        return SupportRequestsRepository()

    async def test_a_request_reads_back_under_its_uuid_with_its_attachments(self, repo):
        attachment = SupportAttachment(
            filename="a.png", file_size=3, content_type="image/png", uploaded_at=NOW
        )
        created = await repo.create(_request(attachments=[attachment]))

        fetched = await repo.get(created.id)

        assert fetched == created
        assert fetched.attachments == [attachment]

    async def test_attachment_urls_for_user_are_their_own_stored_files(self, repo):
        def attached(url: str | None) -> SupportAttachment:
            return SupportAttachment(
                filename="a.png", file_size=3, content_type="image/png", file_url=url
            )

        await repo.create(_request(attachments=[attached("https://f/1"), attached(None)]))
        await repo.create(_request(attachments=[attached("https://f/2")]))
        await repo.create(_request(user_id=OTHER, attachments=[attached("https://f/3")]))

        assert sorted(await repo.attachment_urls_for_user(USER)) == ["https://f/1", "https://f/2"]

    async def test_a_visitor_ticket_has_no_user_and_is_in_no_users_listing(self, repo):
        created = await repo.create(_request(user_id=None, user_email="visitor@example.com"))

        assert (await repo.get(created.id) or created).user_id is None
        assert await repo.page_for_user(USER, skip=0, limit=10) == []

    async def test_pages_are_newest_first_and_filter_by_status(self, repo):
        await repo.create(_request(created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        newest = await repo.create(
            _request(
                created_at=datetime(2026, 2, 1, tzinfo=UTC), status=SupportRequestStatus.RESOLVED
            )
        )
        await repo.create(_request(user_id=OTHER))

        page = await repo.page_for_user(USER, skip=0, limit=10)
        resolved = await repo.page_for_user(
            USER, status=SupportRequestStatus.RESOLVED, skip=0, limit=10
        )

        assert page[0].id == newest.id and len(page) == 2
        assert [r.id for r in resolved] == [newest.id]
        assert await repo.count_for_user_status(USER) == 2
        assert await repo.count_for_user_status(USER, status=SupportRequestStatus.OPEN) == 1
        assert [r.id for r in await repo.page_for_user(USER, skip=1, limit=10)] != [newest.id]

    async def test_triage_updates_and_deletes(self, repo):
        created = await repo.create(_request())

        updated = await repo.update(
            created.id, SupportRequestUpdate(status=SupportRequestStatus.RESOLVED)
        )

        assert updated is not None and updated.status is SupportRequestStatus.RESOLVED
        assert await repo.delete(created.id) is True
        assert await repo.delete(created.id) is False

    async def test_erasure_takes_the_users_requests_and_their_visitor_ones_by_email(self, repo):
        await repo.create(_request())
        await repo.create(_request(user_id=None, user_email="u@example.com"))
        kept = await repo.create(_request(user_id=OTHER, user_email="other@example.com"))

        assert await repo.delete_for_requester(user_id=USER, email="u@example.com") == 2
        assert await repo.get(kept.id) is not None

    async def test_erasure_takes_a_request_by_the_users_id_whatever_email_it_carried(self, repo):
        await repo.create(_request(user_email="old-address@example.com"))
        await repo.create(_request(user_id=OTHER, user_email="u@example.com"))
        kept = await repo.create(_request(user_id=OTHER, user_email="other@example.com"))

        assert await repo.delete_for_requester(user_id=USER, email="u@example.com") == 2
        assert await repo.get(kept.id) is not None


class TestSearchUrls:
    async def test_a_url_is_cached_once_and_the_first_copy_wins(self, pg_engine):
        repo = SearchUrlsRepository()
        url = "https://example.com/page"
        assert await repo.get_by_url(url) is None

        await repo.store_if_absent(SearchUrlDocument(url=url, title="First"))
        await repo.store_if_absent(SearchUrlDocument(url=url, title="Second"))

        found = await repo.get_by_url(url)
        assert found is not None and (found.title, found.favicon) == ("First", None)
        assert await _scalar(pg_engine, "SELECT count(*) FROM search_urls") == 1
