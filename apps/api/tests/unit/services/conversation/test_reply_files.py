"""reply_files: each file a reply's text names that its cards wrote, once per path, in the order they were written."""

from app.constants.chat import ARTIFACT_CARD
from app.services.conversation.reply_files import reply_files
from shared.py.conversation_wire import ReplyFile, ToolDataEntry


def _artifact(event: str, path: str, content_type: str | None = None) -> ToolDataEntry:
    return {
        "tool_name": ARTIFACT_CARD,
        "data": {"event": event, "path": path, "content_type": content_type},
    }


def test_each_written_file_is_listed_once_with_its_type_past_other_cards() -> None:
    cards: list[ToolDataEntry] = [
        _artifact("upsert", "a/report.pdf", "application/pdf"),
        {"tool_name": "search", "data": {"q": "x"}},
        _artifact("delete", "a/old.txt"),
        _artifact("upsert", "a/chart.png", "image/png"),
        _artifact("upsert", "a/report.pdf", "text/plain"),
    ]

    page = "https://app.test/c/c1"

    text = "Saved artifacts/a/report.pdf and /workspace/sessions/s1/artifacts/a/chart.png."

    assert reply_files(cards, text, page) == (
        ReplyFile(path="a/report.pdf", content_type="application/pdf", opens_at=page),
        ReplyFile(path="a/chart.png", content_type="image/png", opens_at=page),
    )


def test_a_file_carries_the_link_its_writing_tool_attached() -> None:
    """Regression: the runtime merge dropped the short link a bot captions a file message with."""
    linked: ToolDataEntry = {
        "tool_name": ARTIFACT_CARD,
        "data": {
            "event": "upsert",
            "path": "report.pdf",
            "content_type": "application/pdf",
            "short_url": "https://heygaia.link/ab12cd",
        },
    }
    page = "https://app.test/c/c1"

    assert reply_files(
        [_artifact("upsert", "report.pdf", "application/pdf"), linked], "Here is report.pdf", page
    ) == (
        ReplyFile(
            path="report.pdf",
            content_type="application/pdf",
            opens_at=page,
            short_url="https://heygaia.link/ab12cd",
        ),
    )


def test_a_files_link_survives_a_later_card_that_carries_none() -> None:
    linked: ToolDataEntry = {
        "tool_name": ARTIFACT_CARD,
        "data": {
            "event": "upsert",
            "path": "report.pdf",
            "short_url": "https://heygaia.link/ab12cd",
        },
    }
    page = "https://app.test/c/c1"

    [file] = reply_files([linked, _artifact("upsert", "report.pdf")], "report.pdf", page)

    assert file.short_url == "https://heygaia.link/ab12cd"


def test_a_file_written_twice_carries_its_newest_link() -> None:
    def linked(url: str) -> ToolDataEntry:
        return {
            "tool_name": ARTIFACT_CARD,
            "data": {"event": "upsert", "path": "report.pdf", "short_url": url},
        }

    [file] = reply_files(
        [linked("https://heygaia.link/old"), linked("https://heygaia.link/new")],
        "report.pdf",
        "https://app.test/c/c1",
    )

    assert file.short_url == "https://heygaia.link/new"


def test_a_reply_naming_one_of_two_changed_files_sends_only_that_one() -> None:
    """Regression for Dec 8: a run that edited two files delivered both, stray .txt included."""
    cards: list[ToolDataEntry] = [
        _artifact("upsert", "notes.txt", "text/plain"),
        _artifact("upsert", "report.pdf", "application/pdf"),
    ]

    files = reply_files(cards, "The summary is in report.pdf.", "https://app.test/c/c1")

    assert [f.path for f in files] == ["report.pdf"]


def test_a_reply_that_names_no_file_sends_none() -> None:
    cards: list[ToolDataEntry] = [_artifact("upsert", "notes.txt", "text/plain")]

    assert reply_files(cards, "All done.", "https://app.test/c/c1") == ()


def test_a_file_is_named_by_the_link_its_tool_attached() -> None:
    linked: ToolDataEntry = {
        "tool_name": ARTIFACT_CARD,
        "data": {
            "event": "upsert",
            "path": "q3.pdf",
            "short_url": "https://heygaia.link/ab12cd",
        },
    }

    files = reply_files([linked], "Open https://heygaia.link/ab12cd", "https://app.test/c/c1")

    assert [f.path for f in files] == ["q3.pdf"]


def test_a_path_inside_a_longer_name_is_not_named() -> None:
    cards: list[ToolDataEntry] = [_artifact("upsert", "port.txt", "text/plain")]

    assert reply_files(cards, "See report.txt and import.txt.bak", "https://app.test/c/c1") == ()
