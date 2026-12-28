"""Content-type handling in the session artifact/upload server (sandboxed_file_response).

Regression fence for the stored-XSS fix: script-capable artifact types must be
served with a sandbox CSP *and* forced to download, while known-safe media may
render inline. A future edit that lets an active type render inline on the API
origin (which holds the session cookie) must fail here.
"""

from collections.abc import Callable
from pathlib import Path

from fastapi.responses import FileResponse
import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from app.services.storage.workspace_path import WorkspacePath
from app.utils.sandboxed_file_response import OpenFileResponse, sandboxed_file_response


def _cd(response: FileResponse) -> str:
    return response.headers.get("content-disposition", "")


@pytest.fixture
def artifact_file(tmp_path: Path) -> Callable[[str], WorkspacePath]:
    def _make(name: str) -> WorkspacePath:
        path = WorkspacePath(tmp_path) / name
        path.write_bytes(b"<svg>x</svg>")
        return path

    return _make


# Script-capable types: sandbox CSP + forced download.
ACTIVE_CASES = [
    ("report.html", "text/html"),
    ("diagram.svg", "image/svg+xml"),
    ("data.xml", "application/xml"),
]

# Known-safe media: rendered inline, no forced download, no CSP.
INLINE_CASES = [
    ("photo.png", "image/png"),
    ("scan.jpg", "image/jpeg"),
    ("doc.pdf", "application/pdf"),
]


@pytest.mark.parametrize(("name", "content_type"), ACTIVE_CASES)
async def test_active_types_are_sandboxed_and_downloaded(
    artifact_file: Callable[[str], WorkspacePath], name: str, content_type: str
) -> None:
    response = await sandboxed_file_response(
        artifact_file(name), cache_control="private, max-age=60"
    )

    assert response.media_type == content_type
    assert response.headers.get("content-security-policy") == "sandbox"
    assert _cd(response).split(";")[0].strip() == "attachment"
    assert response.headers.get("x-content-type-options") == "nosniff"


@pytest.mark.parametrize(("name", "content_type"), INLINE_CASES)
async def test_safe_media_renders_inline(
    artifact_file: Callable[[str], WorkspacePath], name: str, content_type: str
) -> None:
    response = await sandboxed_file_response(
        artifact_file(name), cache_control="private, max-age=60"
    )

    assert response.media_type == content_type
    assert "content-security-policy" not in response.headers
    # Inline: no attachment disposition so <img>/<iframe src> can render it.
    assert "attachment" not in _cd(response)
    assert response.headers.get("x-content-type-options") == "nosniff"


async def test_unknown_type_is_forced_to_download(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    # Anything not on the safe-inline allowlist (here: octet-stream) is
    # downloaded, never rendered.
    response = await sandboxed_file_response(
        artifact_file("mystery.bin"), cache_control="private, max-age=60"
    )

    assert response.media_type == "application/octet-stream"
    assert _cd(response).split(";")[0].strip() == "attachment"


async def test_plain_text_is_downloaded_not_inlined(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    # text/plain is not on the safe-inline allowlist, so it must download.
    response = await sandboxed_file_response(
        artifact_file("notes.txt"), cache_control="private, max-age=60"
    )

    assert response.media_type == "text/plain"
    assert _cd(response).split(";")[0].strip() == "attachment"


async def test_malicious_filename_cannot_break_the_attachment_header(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    # An agent-chosen name with a quote must not close the quoted-string and
    # neuter the attachment disposition — FileResponse RFC-encodes it.
    response = await sandboxed_file_response(
        artifact_file('a".svg'), cache_control="private, max-age=60"
    )

    cd = _cd(response)
    assert cd.split(";")[0].strip() == "attachment"
    # The bare quote is percent-encoded, not emitted raw inside filename="...".
    assert '"a".svg"' not in cd
    assert "%22" in cd


async def _served(response: FileResponse, **headers: str) -> httpx.Response:
    """Send the response over a real ASGI exchange, the way a browser receives it."""
    app = Starlette(routes=[Route("/", lambda _request: response)])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.get("/", headers=headers)


async def test_the_served_bytes_are_the_files_own(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    served = await _served(
        await sandboxed_file_response(
            artifact_file("photo.png"), cache_control="private, max-age=60"
        )
    )

    assert served.status_code == 200
    assert served.content == b"<svg>x</svg>"
    assert served.headers["cache-control"] == "private, max-age=60"


async def test_our_content_type_table_wins_over_the_servers_guess(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    """A .toml is text the agent wrote; the server's own guess would call it opaque bytes."""
    served = await _served(
        await sandboxed_file_response(artifact_file("config.toml"), cache_control="no-store")
    )

    assert served.headers["content-type"].split(";")[0] == "text/plain"


async def test_an_unrecognised_extension_is_served_as_opaque_bytes(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    """A type our table does not know is never left to the server's own guess (text/plain)."""
    served = await _served(
        await sandboxed_file_response(artifact_file("payload.zzz"), cache_control="no-store")
    )

    assert served.headers["content-type"] == "application/octet-stream"
    assert served.headers["content-disposition"].split(";")[0] == "attachment"


@pytest.mark.parametrize(
    ("asked", "status", "content_range", "body"),
    [
        ("bytes=0-3", 206, "bytes 0-3/12", b"<svg"),
        ("bytes=5-", 206, "bytes 5-11/12", b"x</svg>"),
        ("bytes=-6", 206, "bytes 6-11/12", b"</svg>"),
        ("bytes=40-", 416, "bytes */12", b""),
    ],
)
async def test_a_part_of_a_file_can_be_asked_for(
    artifact_file: Callable[[str], WorkspacePath],
    asked: str,
    status: int,
    content_range: str,
    body: bytes,
) -> None:
    response = await sandboxed_file_response(artifact_file("clip.pdf"), cache_control="no-store")

    served = await _served(response, range=asked)

    assert (served.status_code, served.headers["content-range"]) == (status, content_range)
    assert served.content == body


async def test_several_parts_come_in_one_answer(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    response = await sandboxed_file_response(artifact_file("clip.pdf"), cache_control="no-store")

    served = await _served(response, range="bytes=0-3,6-11")

    assert served.status_code == 206
    parts = served.content.split(b"\r\n")
    assert b"<svg" in parts and b"</svg>" in parts


async def test_the_file_that_was_opened_is_the_one_served_and_then_closed(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    path = artifact_file("photo.png")
    file = path.open()
    response = OpenFileResponse(file, media_type="image/png", headers={}, filename=None)
    path.unlink()
    path.write_bytes(b"another file by the same name")

    served = await _served(response)

    assert served.content == b"<svg>x</svg>"
    assert file.closed


async def test_the_headers_are_the_opened_files_before_a_byte_is_sent(
    artifact_file: Callable[[str], WorkspacePath],
) -> None:
    response = await sandboxed_file_response(artifact_file("photo.png"), cache_control="no-store")
    assert response.headers["content-length"] == "12"
    assert response.headers["etag"]
