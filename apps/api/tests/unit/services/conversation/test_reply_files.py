"""reply_files: exactly the files the replying model attached, once per path, in the order the work wrote them."""

from app.constants.chat import ARTIFACT_CARD
from app.services.conversation.reply_files import reply_files
from shared.py.conversation_wire import ReplyFile, ToolDataEntry

PAGE = "https://app.test/c/c1"


def _artifact(
    event: str, path: str, content_type: str | None = None, short_url: str | None = None
) -> ToolDataEntry:
    return {
        "tool_name": ARTIFACT_CARD,
        "data": {
            "event": event,
            "path": path,
            "content_type": content_type,
            "short_url": short_url,
        },
    }


def test_the_work_changed_two_files_and_the_model_attached_one_so_one_is_sent() -> None:
    cards = [_artifact("upsert", "notes.txt", "text/plain"), _artifact("upsert", "report.pdf")]

    assert reply_files(cards, ("report.pdf",), PAGE) == (
        ReplyFile(path="report.pdf", content_type=None, opens_at=PAGE),
    )


def test_the_model_attached_none_so_none_are_sent() -> None:
    cards = [_artifact("upsert", "notes.txt"), _artifact("upsert", "report.pdf")]

    assert reply_files(cards, (), PAGE) == ()


def test_files_come_in_the_order_the_work_wrote_them_not_the_order_attached() -> None:
    cards = [_artifact("upsert", "a.png", "image/png"), _artifact("upsert", "b.pdf")]

    files = reply_files(cards, ("b.pdf", "a.png"), PAGE)

    assert [f.path for f in files] == ["a.png", "b.pdf"]


def test_a_file_written_twice_is_sent_once_with_its_newest_link_and_a_deleted_one_not_at_all() -> (
    None
):
    cards = [
        _artifact("upsert", "r.pdf", short_url="https://heygaia.link/old"),
        _artifact("upsert", "r.pdf"),
        _artifact("upsert", "r.pdf", short_url="https://heygaia.link/new"),
        _artifact("upsert", "gone.txt"),
        _artifact("delete", "gone.txt"),
    ]

    files = reply_files(cards, ("r.pdf", "gone.txt"), PAGE)

    assert [(f.path, f.short_url) for f in files] == [("r.pdf", "https://heygaia.link/new")]


def test_an_attached_path_no_work_wrote_is_sent_as_nothing() -> None:
    assert reply_files([_artifact("upsert", "a.pdf")], ("typo.pdf",), PAGE) == ()


def test_a_file_deleted_by_work_an_earlier_segment_wrote_is_sent_as_nothing() -> None:
    assert reply_files([_artifact("delete", "old.pdf")], ("old.pdf",), PAGE) == ()


def test_a_path_as_the_worker_reports_it_selects_the_file_its_card_stores() -> None:
    cards = [_artifact("upsert", "report.pdf"), _artifact("upsert", "other.pdf")]

    files = reply_files(cards, ("/workspace/sessions/c1/artifacts/report.pdf",), PAGE)

    assert [f.path for f in files] == ["report.pdf"]


def test_a_reply_with_no_recorded_selection_sends_every_file_its_work_wrote() -> None:
    cards = [_artifact("upsert", "a.pdf"), _artifact("upsert", "b.pdf")]

    assert [f.path for f in reply_files(cards, None, PAGE)] == ["a.pdf", "b.pdf"]
