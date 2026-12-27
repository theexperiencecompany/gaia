"""What there is to see of a file before it is opened: what it is, its words, and its pages as pictures."""

import asyncio
import base64
from collections.abc import Callable
import csv
import io
from itertools import islice
import mimetypes
from pathlib import PurePosixPath
import re
from typing import TypeVar
import zipfile

import pymupdf

from app.agents.workspace.paths import detect_content_type
from app.constants.ask_files import (
    GLANCE_MAX_CHARS,
    GLANCE_READ_CHARS,
    GLANCE_READ_SECONDS,
    GLANCE_ROWS,
    PICTURE_BOX,
    PICTURE_QUALITY,
)
from app.constants.files import CSV_MIME
from app.constants.short_links import DOWNLOAD_MIME
from app.models.ask_file_models import FileLook
from app.models.short_link_models import RenderMode
from app.services.links.content import pictures_of, served_type
from app.utils.email_body_normalizer import html_to_text
from app.utils.local_document_parser import extract_office_document, extract_pdf_pages
from app.utils.plain_text import cut_at_word, plain_text
from shared.py.wide_events import log

T = TypeVar("T")

#: What is written in these is read without opening them.
_DOCUMENTS = frozenset({"docx", "doc", "xlsx", "pptx", "rtf", "odt", "ods", "odp", "epub"})
#: A row of a markdown table, and what the line under its head is made of.
_ROW, _RULE = re.compile(r"\|(.*)\|"), frozenset("|:- ")
#: Stands between two cells until the words around them are plain, which drops tabs.
_CELL = "\u241f"
_MARKDOWN, _HTML, _SVG = "text/markdown", "text/html", "image/svg+xml"
_ZIP = "zip"


def type_named(name: str) -> str:
    """Return what a file is by its name; the type of anything when that says nothing."""
    return detect_content_type(name) or mimetypes.guess_type(name)[0] or DOWNLOAD_MIME


async def look_at(name: str, declared: str, data: bytes) -> FileLook:
    """Read what a file is, how many pages it has and how it begins; never raises for what is in it."""
    kind = served_type(declared, data)
    return FileLook(
        name=name,
        # What cannot be looked at keeps the type it came with, which says more than that.
        type=declared if kind.render is RenderMode.DOWNLOAD else kind.mime,
        size_bytes=len(data),
        render=kind.render,
        pages=await _read(_page_count, data) if kind.render is RenderMode.PDF else None,
        glance=await _glance(name, kind.render, declared, data),
    )


async def _glance(name: str, render: RenderMode, declared: str, data: bytes) -> str | None:
    if render is RenderMode.PDF:  # its pages show it
        return None
    is_table = render is RenderMode.TEXT and declared == CSV_MIME
    said = _rows(data.decode()) if is_table else await words_in(name, declared, data)
    return cut_at_word(said.strip(), GLANCE_MAX_CHARS) if said and said.strip() else None


async def words_in(name: str, declared: str, data: bytes) -> str | None:
    """Return all that is written in a file, or the names of what a zip holds; None when nothing can be read."""
    render = served_type(declared, data).render
    suffix = PurePosixPath(name).suffix.removeprefix(".").lower()
    if render in (RenderMode.TEXT, RenderMode.FRAME_ACTIVE):
        said = data.decode()
        if declared == _HTML:
            return html_to_text(said)
        return _words(said) if declared == _MARKDOWN else said
    if render is RenderMode.PDF:
        return await _read(lambda data: "\n\n".join(extract_pdf_pages(data)), data)
    if suffix in _DOCUMENTS:
        return await _read(lambda data: _words(extract_office_document(data, suffix)), data)
    return await _read(_names_in, data) if suffix == _ZIP else None


def _names_in(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        return "\n".join(each.filename for each in packed.infolist() if not each.is_dir())


def _words(markdown: str) -> str:
    """Return the words of markdown, a line for each row of its tables."""
    lines: list[str] = []
    for line in markdown.splitlines():
        row = _ROW.fullmatch(line.strip())
        if row is None:
            lines.append(line)
        elif set(row[1]) - _RULE:
            # Blank lines keep one row from running into the next.
            lines += ["", _CELL.join(cell.strip() for cell in row[1].split("|")), ""]
    return plain_text("\n".join(lines)).replace(_CELL, "\t")


def _rows(table: str) -> str:
    """Return the first rows of a CSV file, their cells apart by tabs."""
    head = islice(csv.reader(io.StringIO(table[:GLANCE_READ_CHARS])), GLANCE_ROWS)
    return "\n".join("\t".join(" ".join(cell.split()) for cell in row) for row in head)


async def _read(read: Callable[[bytes], T], data: bytes) -> T | None:
    """Read something out of a file off the loop; None when it is broken or takes too long."""
    try:
        async with asyncio.timeout(GLANCE_READ_SECONDS):
            return await asyncio.to_thread(read, data)
    except Exception as unreadable:  # whatever is wrong with the file, its card still names it
        log.warning("file.look_failed", error_type=type(unreadable).__name__)
        return None


def _page_count(data: bytes) -> int:
    with pymupdf.open(stream=data) as document:
        return int(document.page_count)


async def pictures(render: RenderMode, data: bytes, most: int) -> list[str]:
    """Return an image, or the first pages of a PDF, as data URLs; none for a type nobody draws."""
    if render is RenderMode.IMAGE_SVG:
        return [_data_url(_SVG, data)]
    return await asyncio.to_thread(_drawn, render, data, most)


def _drawn(render: RenderMode, data: bytes, most: int) -> list[str]:
    drawn: list[str] = []
    for picture in islice(pictures_of(render, data, PICTURE_BOX), most):
        out = io.BytesIO()
        picture.convert("RGBA" if picture.has_transparency_data else "RGB").save(
            out, format="WEBP", quality=PICTURE_QUALITY
        )
        drawn.append(_data_url("image/webp", out.getvalue()))
    return drawn


def _data_url(type_: str, data: bytes) -> str:
    return f"data:{type_};base64,{base64.b64encode(data).decode()}"
