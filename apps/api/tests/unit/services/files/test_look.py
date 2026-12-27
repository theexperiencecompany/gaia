"""What there is to see of a file before it is opened, whatever is in it."""

import base64
import io
import zipfile

from PIL import Image
import pymupdf
import pytest

from app.constants.ask_files import GLANCE_MAX_CHARS, PICTURE_BOX
from app.models.short_link_models import RenderMode
from app.services.files.look import look_at, pictures, type_named, words_in

pytestmark = pytest.mark.unit

_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_OFFICE = "http://schemas.openxmlformats.org"


def _docx(words: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as packed:
        packed.writestr(
            "[Content_Types].xml",
            f'<Types xmlns="{_OFFICE}/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/></Types>',
        )
        packed.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{_OFFICE}/package/2006/relationships"><Relationship Id="r1" '
            f'Type="{_OFFICE}/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        packed.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{_WORD}"><w:body><w:p><w:r><w:t>{words}</w:t></w:r></w:p>'
            "</w:body></w:document>",
        )
    return out.getvalue()


@pytest.mark.parametrize(
    ("name", "data", "render", "glance"),
    [
        (
            "plan.md",
            b"# Plan\n\n| Day | Where |\n|---|:--|\n| Monday | *Oslo* |\n",
            RenderMode.TEXT,
            "Plan\nDay\tWhere\nMonday\tOslo",
        ),
        (
            "rooms.csv",
            b'Room,Price\nRiverside,"2,400"\n' + b"More,1\n" * 20,
            RenderMode.TEXT,
            "Room\tPrice\nRiverside\t2,400\nMore\t1",
        ),
        (
            "page.html",
            b"<p>Hello <b>Dana</b></p><script>x()</script>",
            RenderMode.FRAME_ACTIVE,
            "Hello",
        ),
        ("offer.docx", _docx("The offer stands."), RenderMode.DOWNLOAD, "The offer stands."),
        ("all.zip", b"PK\x05\x06" + bytes(18), RenderMode.DOWNLOAD, None),
        # Called a PDF, and none.
        ("offer.pdf", b"not a pdf", RenderMode.DOWNLOAD, None),
        ("empty.txt", b"", RenderMode.TEXT, None),
    ],
)
async def test_a_file_is_known_by_what_is_in_it(
    name: str, data: bytes, render: RenderMode, glance: str | None
) -> None:
    look = await look_at(name, type_named(name), data)
    assert (look.name, look.size_bytes, look.render, look.pages) == (name, len(data), render, None)
    if glance is None:
        assert look.glance is None
    else:
        assert (look.glance or "").startswith(glance)
        assert "x()" not in (look.glance or "")


def _zip(*names: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as packed:
        for name in names:
            packed.writestr(name, "")
    return out.getvalue()


def _pdf(words: str) -> bytes:
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), words)
        return bytes(document.tobytes())


@pytest.mark.parametrize(
    ("name", "data", "words"),
    [
        ("invoice.pdf", _pdf("Total $3,600"), "Total $3,600"),
        ("hours.csv", b"Day,Hours\n" + b"Monday,1\n" * 20 + b"Friday,8\n", "Friday,8"),
        ("offer.docx", _docx("The offer stands."), "The offer stands."),
        ("all.zip", _zip("logo/", "logo/dark.svg", "hours.csv"), "logo/dark.svg\nhours.csv"),
        ("photo.png", b"\x89PNG\r\n\x1a\n", None),
        ("broken.zip", b"PK", None),
    ],
)
async def test_all_that_is_written_in_a_file_is_read(
    name: str, data: bytes, words: str | None
) -> None:
    said = await words_in(name, type_named(name), data)
    if words is None:
        assert said is None
    else:
        assert words in (said or "")
        assert "logo/\n" not in (said or "")


async def test_a_long_text_is_only_begun() -> None:
    look = await look_at("a.txt", "text/plain", b"word " * 1000)
    assert look.glance is not None
    assert len(look.glance) <= GLANCE_MAX_CHARS
    assert look.glance.endswith("…")


async def test_a_picture_fits_the_box_it_is_looked_at_in() -> None:
    out = io.BytesIO()
    Image.new("CMYK", (4000, 1000)).save(out, format="JPEG")
    [picture] = await pictures(RenderMode.IMAGE, out.getvalue(), 5)
    head, _, data = picture.partition(",")
    with Image.open(io.BytesIO(base64.b64decode(data))) as drawn:
        assert (head, drawn.format, drawn.width) == (
            "data:image/webp;base64",
            "WEBP",
            PICTURE_BOX[0],
        )


@pytest.mark.parametrize("render", [RenderMode.PDF, RenderMode.IMAGE, RenderMode.DOWNLOAD])
async def test_what_cannot_be_drawn_has_no_picture(render: RenderMode) -> None:
    assert await pictures(render, b"%PDF-1.7 broken", 3) == []
