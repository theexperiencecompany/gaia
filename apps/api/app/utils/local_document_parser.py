"""
Local, offline document-to-Markdown extraction.

Uses pdf_inspector for text-based PDFs, stdlib OOXML extractors for PPTX and
XLSX (preserving slide numbers, speaker notes, alt-text, sheet names, cell
background colors, and comments), and anydoc for DOCX/CSV/RTF/EPUB/ODT and as
a fallback when OOXML parsing fails.

Every function here is synchronous and CPU-bound; callers must offload to a
thread (e.g. asyncio.to_thread) to avoid blocking the event loop. All
functions take raw bytes in memory, so callers never need a temp file.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
import colorsys
from dataclasses import dataclass, field
import io
import posixpath
import re
from typing import Protocol
import zipfile

import anydoc
from defusedxml import ElementTree as DefusedET
import pdf_inspector


class _XmlElement(Protocol):
    @property
    def tag(self) -> str: ...
    @property
    def text(self) -> str | None: ...
    @property
    def attrib(self) -> Mapping[str, str]: ...

    def __iter__(self) -> Iterator[_XmlElement]: ...
    def iter(self, tag: str | None = None) -> Iterator[_XmlElement]: ...


def _attr(elem: _XmlElement, name: str, default: str = "") -> str:
    return elem.attrib.get(name, default)


def _attr_opt(elem: _XmlElement, name: str) -> str | None:
    return elem.attrib.get(name)


_OOXML_FALLBACK_ERRORS = (zipfile.BadZipFile, DefusedET.ParseError, KeyError, ValueError)
_REL_ID_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_SLIDE_FILE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_SHEET_FILE_RE = re.compile(r"^xl/worksheets/sheet(\d+)\.xml$")
_CELL_COL_RE = re.compile(r"^([A-Za-z]+)")
_HEX_CHARS = frozenset("0123456789ABCDEF")
_DEFAULT_FILL_RGBS = frozenset({"000000", "FFFFFF"})
_SKIP_NOTES_PH_TYPES = frozenset({"sldNum", "sldImg", "hdr", "ftr", "dt"})
_THEME_COLOR_TAGS = (
    "lt1",
    "dk1",
    "lt2",
    "dk2",
    "accent1",
    "accent2",
    "accent3",
    "accent4",
    "accent5",
    "accent6",
    "hlink",
    "folHlink",
)
_MAX_EMPTY_COLORED_CELLS = 2000


@dataclass
class PdfClassification:
    needs_ocr: bool
    confidence: float = 0.0
    pages_needing_ocr: list[int] = field(default_factory=list)


def classify_pdf(data: bytes) -> PdfClassification:
    """Classify a PDF as locally-extractable (text-based) or needing OCR.

    Uses pdf_inspector.classify_pdf_bytes, which skips building the full
    parse result -- cheaper than a full extraction just to read the type.
    """
    result = pdf_inspector.classify_pdf_bytes(data)
    return PdfClassification(
        needs_ocr=result.pdf_type != "text_based",
        confidence=result.confidence,
        pages_needing_ocr=list(result.pages_needing_ocr),
    )


def extract_pdf_pages(data: bytes) -> list[str]:
    """Extract every page of a text-based PDF to Markdown in a single native call."""
    result = pdf_inspector.extract_pages_markdown_bytes(data)
    return [page.markdown for page in result.pages]


def extract_office_document(data: bytes, suffix: str) -> str:
    """Convert a DOCX/XLSX/PPTX/CSV file to a single Markdown string."""
    ext = suffix.lower().lstrip(".")
    if ext == "pptx":
        try:
            extracted = _extract_pptx_markdown(data)
            if extracted:
                return extracted
        except _OOXML_FALLBACK_ERRORS:
            pass
    elif ext == "xlsx":
        try:
            extracted = _extract_xlsx_markdown(data)
            if extracted:
                return extracted
        except _OOXML_FALLBACK_ERRORS:
            pass
    return anydoc.to_markdown_bytes(data, format=anydoc.format_from_extension(suffix))


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_xml_member(zf: zipfile.ZipFile, member: str) -> _XmlElement | None:
    try:
        raw = zf.read(member)
    except KeyError:
        return None
    return DefusedET.fromstring(raw)


def _resolve_rel_target(base_dir: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _read_relationships(
    zf: zipfile.ZipFile, rels_path: str, base_dir: str
) -> dict[str, tuple[str, str]]:
    root = _parse_xml_member(zf, rels_path)
    if root is None:
        return {}
    rels: dict[str, tuple[str, str]] = {}
    for child in root:
        if _local_name(child.tag) != "Relationship":
            continue
        if _attr_opt(child, "TargetMode") == "External":
            continue
        rel_id = _attr_opt(child, "Id")
        target = _attr_opt(child, "Target")
        if rel_id and target:
            rels[rel_id] = (_attr(child, "Type"), _resolve_rel_target(base_dir, target))
    return rels


def _escape_md_cell(value: str) -> str:
    return (
        value.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").replace("|", "\\|").strip()
    )


def _format_markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    if width == 0:
        return ""
    normalized = [[_escape_md_cell(c) for c in row] + [""] * (width - len(row)) for row in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    separator = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(row) + " |" for row in normalized[1:]]
    return "\n".join([header, separator, *body])


# ---------------------------------------------------------------------------
# PowerPoint (.pptx) extraction
# ---------------------------------------------------------------------------


def _pptx_slide_paths(zf: zipfile.ZipFile) -> list[str]:
    members = set(zf.namelist())
    pres = _parse_xml_member(zf, "ppt/presentation.xml")
    rels = _read_relationships(zf, "ppt/_rels/presentation.xml.rels", "ppt")
    ordered: list[str] = []
    if pres is not None:
        for elem in pres.iter():
            if _local_name(elem.tag) != "sldId":
                continue
            rel_id = elem.attrib.get(_REL_ID_ATTR)
            if rel_id and rel_id in rels:
                path = rels[rel_id][1]
                if path in members:
                    ordered.append(path)
    if ordered:
        return ordered
    matched = [
        (int(m.group(1)), name) for name in members if (m := _SLIDE_FILE_RE.match(name)) is not None
    ]
    return [name for _, name in sorted(matched)]


def _pptx_paragraph_text(para: _XmlElement) -> str:
    parts: list[str] = []
    for child in para:
        name = _local_name(child.tag)
        if name in ("r", "fld"):
            parts.extend(el.text for el in child if _local_name(el.tag) == "t" and el.text)
        elif name == "br":
            parts.append("\n")
        elif name == "tab":
            parts.append("\t")
    return "".join(parts).strip()


def _pptx_txbody_paragraphs(parent: _XmlElement) -> list[str]:
    paragraphs: list[str] = []
    for child in parent:
        if _local_name(child.tag) != "txBody":
            continue
        for para in child:
            if _local_name(para.tag) != "p":
                continue
            text = _pptx_paragraph_text(para)
            if text:
                paragraphs.append(text)
    return paragraphs


def _pptx_shape_alt_text(shape: _XmlElement) -> str | None:
    for child in shape:
        if _local_name(child.tag) not in ("nvSpPr", "nvPicPr", "nvGraphicFramePr"):
            continue
        for sub in child:
            if _local_name(sub.tag) != "cNvPr":
                continue
            title = _attr(sub, "title").strip()
            descr = _attr(sub, "descr").strip()
            if title and descr and title != descr and title not in descr:
                return f"{title}: {descr}"
            return descr or title or None
    return None


def _pptx_table_markdown(tbl: _XmlElement) -> str:
    rows: list[list[str]] = []
    for tr in tbl:
        if _local_name(tr.tag) != "tr":
            continue
        row: list[str] = []
        for tc in tr:
            if _local_name(tc.tag) == "tc":
                row.append(" ".join(_pptx_txbody_paragraphs(tc)))
        if row:
            rows.append(row)
    return _format_markdown_table(rows)


def _pptx_alternate_choice(alt: _XmlElement) -> _XmlElement | None:
    choice = next((c for c in alt if _local_name(c.tag) == "Choice"), None)
    if choice is not None:
        return choice
    return next((c for c in alt if _local_name(c.tag) == "Fallback"), None)


def _collect_pptx_shape(shape: _XmlElement, blocks: list[str]) -> None:
    paragraphs = _pptx_txbody_paragraphs(shape)
    blocks.extend(paragraphs)
    alt = _pptx_shape_alt_text(shape)
    if alt and alt not in paragraphs:
        blocks.append(f"[Alt: {alt}]")


def _collect_pptx_graphic_frame(frame: _XmlElement, blocks: list[str]) -> None:
    alt = _pptx_shape_alt_text(frame)
    if alt:
        blocks.append(f"[Graphic: {alt}]")
    for elem in frame.iter():
        if _local_name(elem.tag) == "tbl":
            table_md = _pptx_table_markdown(elem)
            if table_md:
                blocks.append(table_md)


def _collect_pptx_tree_blocks(container: _XmlElement, blocks: list[str]) -> None:
    for child in container:
        name = _local_name(child.tag)
        if name == "grpSp":
            _collect_pptx_tree_blocks(child, blocks)
        elif name == "AlternateContent":
            branch = _pptx_alternate_choice(child)
            if branch is not None:
                _collect_pptx_tree_blocks(branch, blocks)
        elif name == "sp":
            _collect_pptx_shape(child, blocks)
        elif name == "pic":
            if alt := _pptx_shape_alt_text(child):
                blocks.append(f"[Image: {alt}]")
        elif name == "graphicFrame":
            _collect_pptx_graphic_frame(child, blocks)


def _pptx_is_skipped_notes_placeholder(shape: _XmlElement) -> bool:
    for elem in shape.iter():
        if _local_name(elem.tag) == "ph" and _attr_opt(elem, "type") in _SKIP_NOTES_PH_TYPES:
            return True
    return False


def _pptx_slide_notes(zf: zipfile.ZipFile, slide_path: str) -> str:
    slide_dir = posixpath.dirname(slide_path)
    rels_path = posixpath.join(slide_dir, "_rels", f"{posixpath.basename(slide_path)}.rels")
    rels = _read_relationships(zf, rels_path, slide_dir)
    notes_path = next(
        (path for rtype, path in rels.values() if rtype.endswith("/notesSlide")), None
    )
    if notes_path is None:
        return ""
    notes_root = _parse_xml_member(zf, notes_path)
    if notes_root is None:
        return ""
    lines: list[str] = []
    for elem in notes_root.iter():
        if _local_name(elem.tag) == "sp" and not _pptx_is_skipped_notes_placeholder(elem):
            lines.extend(_pptx_txbody_paragraphs(elem))
    return "\n".join(lines)


def _extract_pptx_markdown(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        slide_paths = _pptx_slide_paths(zf)
        sections: list[str] = []
        for idx, slide_path in enumerate(slide_paths, start=1):
            root = _parse_xml_member(zf, slide_path)
            if root is None:
                continue
            blocks: list[str] = []
            for elem in root.iter():
                if _local_name(elem.tag) == "spTree":
                    _collect_pptx_tree_blocks(elem, blocks)
                    break
            notes = _pptx_slide_notes(zf, slide_path)
            if notes:
                blocks.append(f"Notes: {notes}")
            section_lines = [f"## Slide {idx}", *blocks]
            sections.append("\n\n".join(section_lines))
        return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# Excel (.xlsx) extraction
# ---------------------------------------------------------------------------


def _col_letters_to_index(cell_ref: str) -> int | None:
    match = _CELL_COL_RE.match(cell_ref)
    if match is None:
        return None
    col = 0
    for ch in match.group(1).upper():
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return col - 1


def _normalize_rgb(raw_rgb: str) -> str | None:
    cleaned = raw_rgb.strip().upper()
    if len(cleaned) == 8:
        if cleaned[:2] == "00":
            return None
        cleaned = cleaned[2:]
    if len(cleaned) != 6 or any(ch not in _HEX_CHARS for ch in cleaned):
        return None
    if cleaned in _DEFAULT_FILL_RGBS:
        return None
    return cleaned


def _apply_tint(hex_rgb: str, tint: float) -> str:
    r, g, b = (int(hex_rgb[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    lum = lum * (1.0 + tint) if tint < 0 else lum * (1.0 - tint) + tint
    lum = max(0.0, min(1.0, lum))
    nr, ng, nb = colorsys.hls_to_rgb(h, lum, s)
    return f"{round(nr * 255):02X}{round(ng * 255):02X}{round(nb * 255):02X}"


def _read_xlsx_theme_colors(
    zf: zipfile.ZipFile, wb_rels: dict[str, tuple[str, str]]
) -> dict[int, str]:
    theme_path = next(
        (path for rtype, path in wb_rels.values() if rtype.endswith("/theme")),
        "xl/theme/theme1.xml",
    )
    root = _parse_xml_member(zf, theme_path)
    if root is None:
        return {}
    scheme = next((el for el in root.iter() if _local_name(el.tag) == "clrScheme"), None)
    if scheme is None:
        return {}
    by_tag: dict[str, str] = {}
    for child in scheme:
        for clr in child:
            clr_tag = _local_name(clr.tag)
            val = _attr_opt(clr, "val") if clr_tag == "srgbClr" else _attr_opt(clr, "lastClr")
            if val:
                by_tag[_local_name(child.tag)] = val.upper()
                break
    return {idx: by_tag[tag] for idx, tag in enumerate(_THEME_COLOR_TAGS) if tag in by_tag}


def _resolve_fg_color(fg: _XmlElement, theme_colors: dict[int, str]) -> str | None:
    rgb = _attr_opt(fg, "rgb")
    if rgb is not None:
        return _normalize_rgb(rgb)
    theme_raw = _attr_opt(fg, "theme")
    if theme_raw is None:
        return None
    try:
        base_rgb = theme_colors.get(int(theme_raw))
    except ValueError:
        return None
    if base_rgb is None:
        return None
    tint_raw = _attr_opt(fg, "tint")
    if tint_raw is not None:
        try:
            base_rgb = _apply_tint(base_rgb, float(tint_raw))
        except ValueError:
            return None
    return _normalize_rgb(base_rgb)


def _extract_fill_color(fill: _XmlElement, theme_colors: dict[int, str]) -> str | None:
    for child in fill:
        if _local_name(child.tag) != "patternFill":
            continue
        if _attr_opt(child, "patternType") != "solid":
            return None
        for sub in child:
            if _local_name(sub.tag) == "fgColor":
                return _resolve_fg_color(sub, theme_colors)
    return None


def _read_xlsx_style_colors(zf: zipfile.ZipFile, theme_colors: dict[int, str]) -> list[str | None]:
    root = _parse_xml_member(zf, "xl/styles.xml")
    if root is None:
        return []
    fills: list[str | None] = []
    style_colors: list[str | None] = []
    for child in root:
        name = _local_name(child.tag)
        if name == "fills":
            fills = [
                _extract_fill_color(f, theme_colors) for f in child if _local_name(f.tag) == "fill"
            ]
        elif name == "cellXfs":
            for xf in child:
                if _local_name(xf.tag) != "xf":
                    continue
                if _attr_opt(xf, "applyFill") == "0":
                    style_colors.append(None)
                    continue
                try:
                    fill_id = int(_attr(xf, "fillId", "0"))
                except ValueError:
                    style_colors.append(None)
                    continue
                style_colors.append(fills[fill_id] if 0 <= fill_id < len(fills) else None)
    return style_colors


def _read_xlsx_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    root = _parse_xml_member(zf, "xl/sharedStrings.xml")
    if root is None:
        return []
    strings: list[str] = []
    for child in root:
        if _local_name(child.tag) != "si":
            continue
        text = "".join(el.text or "" for el in child.iter() if _local_name(el.tag) == "t")
        strings.append(text)
    return strings


def _xlsx_sheet_entries(
    zf: zipfile.ZipFile, wb_rels: dict[str, tuple[str, str]]
) -> list[tuple[str, str]]:
    members = set(zf.namelist())
    wb = _parse_xml_member(zf, "xl/workbook.xml")
    entries: list[tuple[str, str]] = []
    if wb is not None:
        for elem in wb.iter():
            if _local_name(elem.tag) != "sheet":
                continue
            name = _attr_opt(elem, "name") or "Sheet"
            rel_id = _attr_opt(elem, _REL_ID_ATTR)
            if rel_id and rel_id in wb_rels:
                path = wb_rels[rel_id][1]
                if path in members:
                    entries.append((name, path))
    if entries:
        return entries
    matched = [
        (int(m.group(1)), name) for name in members if (m := _SHEET_FILE_RE.match(name)) is not None
    ]
    return [(f"Sheet{idx}", path) for idx, path in sorted(matched)]


def _xlsx_cell_value(cell: _XmlElement, shared_strings: list[str]) -> str:
    cell_type = _attr(cell, "t")
    if cell_type == "inlineStr":
        return "".join(el.text or "" for el in cell.iter() if _local_name(el.tag) == "t")
    val_elem = next((c for c in cell if _local_name(c.tag) == "v"), None)
    if val_elem is None or val_elem.text is None:
        return ""
    raw = val_elem.text
    if cell_type == "s":
        try:
            idx = int(raw)
        except ValueError:
            return raw
        return shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
    if cell_type == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if cell_type in ("", "n") and raw.endswith(".0") and raw[:-2].lstrip("-").isdigit():
        return raw[:-2]
    return raw


def _xlsx_cell_color(cell: _XmlElement, style_colors: list[str | None]) -> str | None:
    style_attr = _attr_opt(cell, "s")
    if style_attr is None:
        return None
    try:
        idx = int(style_attr)
    except ValueError:
        return None
    return style_colors[idx] if 0 <= idx < len(style_colors) else None


def _parse_xlsx_sheet_cells(
    sheet_root: _XmlElement, shared_strings: list[str], style_colors: list[str | None]
) -> list[dict[int, tuple[str, str | None]]]:
    sheet_data = next((el for el in sheet_root if _local_name(el.tag) == "sheetData"), None)
    if sheet_data is None:
        return []
    rows: list[dict[int, tuple[str, str | None]]] = []
    for row_elem in sheet_data:
        if _local_name(row_elem.tag) != "row":
            continue
        cells: dict[int, tuple[str, str | None]] = {}
        fallback_col = 0
        for cell in row_elem:
            if _local_name(cell.tag) != "c":
                continue
            ref = _attr(cell, "r")
            col = _col_letters_to_index(ref)
            if col is None:
                col = fallback_col
            fallback_col = col + 1
            val = _xlsx_cell_value(cell, shared_strings)
            color = _xlsx_cell_color(cell, style_colors)
            if val or color:
                cells[col] = (val, color)
        rows.append(cells)
    return rows


def _format_xlsx_cell(val: str, color: str | None, include_empty_colors: bool) -> str:
    if val and color:
        return f"{val} [bg:#{color}]"
    if val:
        return val
    if color and include_empty_colors:
        return f"[bg:#{color}]"
    return ""


def _render_xlsx_sheet_grid(
    raw_rows: list[dict[int, tuple[str, str | None]]],
) -> list[list[str]]:
    empty_colored = sum(
        1 for row in raw_rows for val, color in row.values() if not val and color is not None
    )
    include_empty_colors = 0 < empty_colored <= _MAX_EMPTY_COLORED_CELLS
    formatted_rows: list[dict[int, str]] = []
    max_col = -1
    for row in raw_rows:
        rendered = {
            col: text
            for col, (val, color) in row.items()
            if (text := _format_xlsx_cell(val, color, include_empty_colors))
        }
        if rendered:
            row_max = max(rendered)
            max_col = max(max_col, row_max)
        formatted_rows.append(rendered)
    if max_col < 0:
        return []
    first = next(i for i, r in enumerate(formatted_rows) if r)
    last = next(i for i in range(len(formatted_rows) - 1, -1, -1) if formatted_rows[i])
    grid: list[list[str]] = []
    for row in formatted_rows[first : last + 1]:
        if not row and not include_empty_colors:
            continue
        grid.append([row.get(c, "") for c in range(max_col + 1)])
    return grid


def _xlsx_sheet_comments(zf: zipfile.ZipFile, sheet_path: str) -> list[str]:
    sheet_dir = posixpath.dirname(sheet_path)
    rels_path = posixpath.join(sheet_dir, "_rels", f"{posixpath.basename(sheet_path)}.rels")
    rels = _read_relationships(zf, rels_path, sheet_dir)
    comments_path = next(
        (path for rtype, path in rels.values() if rtype.endswith("/comments")), None
    )
    if comments_path is None:
        return []
    root = _parse_xml_member(zf, comments_path)
    if root is None:
        return []
    entries: list[str] = []
    for elem in root.iter():
        if _local_name(elem.tag) != "comment":
            continue
        ref = _attr(elem, "ref")
        text = "".join(t.text or "" for t in elem.iter() if _local_name(t.tag) == "t").strip()
        if text:
            entries.append(f"- {ref}: {text}" if ref else f"- {text}")
    return entries


def _extract_xlsx_markdown(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        wb_rels = _read_relationships(zf, "xl/_rels/workbook.xml.rels", "xl")
        theme_colors = _read_xlsx_theme_colors(zf, wb_rels)
        style_colors = _read_xlsx_style_colors(zf, theme_colors)
        shared_strings = _read_xlsx_shared_strings(zf)
        sections: list[str] = []
        for name, sheet_path in _xlsx_sheet_entries(zf, wb_rels):
            sheet_root = _parse_xml_member(zf, sheet_path)
            if sheet_root is None:
                continue
            raw_rows = _parse_xlsx_sheet_cells(sheet_root, shared_strings, style_colors)
            grid = _render_xlsx_sheet_grid(raw_rows)
            comments = _xlsx_sheet_comments(zf, sheet_path)
            parts = [f"## Sheet: {name}"]
            table_md = _format_markdown_table(grid)
            if table_md:
                parts.append(table_md)
            if comments:
                parts.append("Comments:\n" + "\n".join(comments))
            sections.append("\n\n".join(parts))
        return "\n\n".join(sections)
