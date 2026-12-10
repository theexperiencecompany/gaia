"""reply_files: each file a reply's text names that its cards wrote, once per path, in the order they were written."""

import base64
import time

from app.constants.chat import ARTIFACT_CARD
from app.models.short_link_models import ShortLinkTargetType, WorkspaceFileTarget
from app.services.conversation.reply_files import reply_files
from app.services.links.placeholder_tokens import PLACEHOLDER_PREFIX, link_placeholder
from shared.py.conversation_wire import ReplyFile, ToolDataEntry

CONV = "c1"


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

    assert reply_files(cards, text, CONV, page) == (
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
        [_artifact("upsert", "report.pdf", "application/pdf"), linked],
        "Here is report.pdf",
        CONV,
        page,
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

    [file] = reply_files([linked, _artifact("upsert", "report.pdf")], "report.pdf", CONV, page)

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
        CONV,
        "https://app.test/c/c1",
    )

    assert file.short_url == "https://heygaia.link/new"


def test_a_reply_that_names_no_file_sends_none() -> None:
    cards: list[ToolDataEntry] = [_artifact("upsert", "notes.txt", "text/plain")]

    assert reply_files(cards, "All done.", CONV, "https://app.test/c/c1") == ()


def test_a_file_is_named_by_the_placeholder_of_the_link_its_tool_attached() -> None:
    """Regression: the stored reply carries gaia-link:, never the resolved URL."""
    linked: ToolDataEntry = {
        "tool_name": ARTIFACT_CARD,
        "data": {"event": "upsert", "path": "q3.pdf", "short_url": "https://heygaia.link/ab12cd"},
    }
    placeholder = link_placeholder(
        WorkspaceFileTarget(
            type=ShortLinkTargetType.WORKSPACE_FILE, conversation_id=CONV, path="q3.pdf"
        )
    )

    files = reply_files([linked], f"Open [it]({placeholder})", CONV, "https://app.test/c/c1")

    assert [f.path for f in files] == ["q3.pdf"]


def test_a_reply_naming_a_nested_file_does_not_send_one_of_the_same_name_elsewhere() -> None:
    cards: list[ToolDataEntry] = [
        _artifact("upsert", "report.pdf"),
        _artifact("upsert", "a/report.pdf"),
    ]

    files = reply_files(cards, "See artifacts/a/report.pdf", CONV, "https://app.test/c/c1")

    assert [f.path for f in files] == ["a/report.pdf"]


def test_a_path_inside_a_longer_name_is_not_named() -> None:
    cards: list[ToolDataEntry] = [_artifact("upsert", "port.txt", "text/plain")]

    assert (
        reply_files(cards, "See report.txt and import.txt.bak", CONV, "https://app.test/c/c1") == ()
    )


def test_a_file_is_named_by_a_legacy_base64_placeholder() -> None:
    target = WorkspaceFileTarget(
        type=ShortLinkTargetType.WORKSPACE_FILE, conversation_id=CONV, path="reports/Q3 plan.html"
    )
    legacy = (
        PLACEHOLDER_PREFIX
        + base64.urlsafe_b64encode(target.model_dump_json().encode()).rstrip(b"=").decode()
    )
    linked: ToolDataEntry = {
        "tool_name": ARTIFACT_CARD,
        "data": {
            "event": "upsert",
            "path": "reports/Q3 plan.html",
            "short_url": "https://heygaia.link/ab12cd",
        },
    }

    files = reply_files([linked], f"Open [it]({legacy})", CONV, "https://app.test/c/c1")

    assert [f.path for f in files] == ["reports/Q3 plan.html"]


def test_a_very_long_unbroken_token_does_not_stall_the_path_search() -> None:
    cards: list[ToolDataEntry] = [_artifact("upsert", "report.pdf")]

    started = time.perf_counter()
    files = reply_files(cards, "a" * 200_000 + " report.pdf", CONV, "https://app.test/c/c1")

    assert [f.path for f in files] == ["report.pdf"]
    assert time.perf_counter() - started < 2
