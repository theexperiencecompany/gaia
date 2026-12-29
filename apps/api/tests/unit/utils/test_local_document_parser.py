"""Unit tests for app.utils.local_document_parser PPTX and XLSX extraction."""

import io
from unittest.mock import patch
import zipfile

import pytest

from app.utils.local_document_parser import (
    _MAX_EMPTY_COLORED_CELLS,
    extract_office_document,
)

_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_XL_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _build_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _pptx_slide(body_xml: str) -> str:
    return (
        f'<p:sld xmlns:p="{_P_NS}" xmlns:a="{_A_NS}" xmlns:r="{_R_NS}">'
        f"<p:cSld><p:spTree>{body_xml}</p:spTree></p:cSld></p:sld>"
    )


def _pptx_text_shape(text: str, *, descr: str = "", title: str = "") -> str:
    attrs = ""
    if descr:
        attrs += f' descr="{descr}"'
    if title:
        attrs += f' title="{title}"'
    return (
        "<p:sp>"
        f'<p:nvSpPr><p:cNvPr id="2" name="TextBox"{attrs}/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f"<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody>"
        "</p:sp>"
    )


@pytest.mark.unit
class TestPptxExtraction:
    def test_respects_presentation_slide_order_and_emits_slide_headers(self) -> None:
        """Slide order comes from presentation.xml rels, not alphabetical filenames."""
        pres = (
            f'<p:presentation xmlns:p="{_P_NS}" xmlns:r="{_R_NS}">'
            '<p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst>'
            "</p:presentation>"
        )
        rels = (
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>'
            "</Relationships>"
        )
        data = _build_zip(
            {
                "ppt/presentation.xml": pres,
                "ppt/_rels/presentation.xml.rels": rels,
                "ppt/slides/slide1.xml": _pptx_slide(_pptx_text_shape("Second in deck")),
                "ppt/slides/slide2.xml": _pptx_slide(_pptx_text_shape("First in deck")),
            }
        )

        md = extract_office_document(data, ".pptx")

        assert md.index("## Slide 1") < md.index("First in deck") < md.index("## Slide 2")
        assert md.index("## Slide 2") < md.index("Second in deck")

    def test_extracts_tables_alt_text_grouped_shapes_and_speaker_notes(self) -> None:
        """Tables, image alt-text, grouped text, and speaker notes (minus slide numbers) survive."""
        pic = (
            "<p:pic>"
            '<p:nvPicPr><p:cNvPr id="3" name="Pic" title="Chart" descr="Q4 revenue curve"/>'
            "<p:cNvPicPr/><p:nvPr/></p:nvPicPr>"
            "</p:pic>"
        )
        table = (
            "<p:graphicFrame>"
            '<p:nvGraphicFramePr><p:cNvPr id="4" name="Tbl"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            "<a:graphic><a:graphicData><a:tbl>"
            "<a:tr><a:tc><a:txBody><a:p><a:r><a:t>Metric</a:t></a:r></a:p></a:txBody></a:tc>"
            "<a:tc><a:txBody><a:p><a:r><a:t>Value</a:t></a:r></a:p></a:txBody></a:tc></a:tr>"
            "<a:tr><a:tc><a:txBody><a:p><a:r><a:t>ARR</a:t></a:r></a:p></a:txBody></a:tc>"
            "<a:tc><a:txBody><a:p><a:r><a:t>$5M</a:t></a:r></a:p></a:txBody></a:tc></a:tr>"
            "</a:tbl></a:graphicData></a:graphic>"
            "</p:graphicFrame>"
        )
        grouped = f"<p:grpSp>{_pptx_text_shape('Grouped callout')}</p:grpSp>"
        slide_rels = (
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
            "</Relationships>"
        )
        notes = (
            f'<p:notes xmlns:p="{_P_NS}" xmlns:a="{_A_NS}">'
            "<p:cSld><p:spTree>"
            '<p:sp><p:nvSpPr><p:cNvPr id="1" name="Num"/><p:cNvSpPr/><p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr>'
            "<p:txBody><a:p><a:r><a:t>99</a:t></a:r></a:p></p:txBody></p:sp>"
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Body"/><p:cNvSpPr/><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>'
            "<p:txBody><a:p><a:r><a:t>Remember to mention EMEA growth.</a:t></a:r></a:p></p:txBody></p:sp>"
            "</p:spTree></p:cSld></p:notes>"
        )
        data = _build_zip(
            {
                "ppt/slides/slide1.xml": _pptx_slide(pic + table + grouped),
                "ppt/slides/_rels/slide1.xml.rels": slide_rels,
                "ppt/notesSlides/notesSlide1.xml": notes,
            }
        )

        md = extract_office_document(data, ".pptx")

        assert "## Slide 1" in md
        assert "[Image: Chart: Q4 revenue curve]" in md
        assert "| Metric | Value |" in md
        assert "| ARR | $5M |" in md
        assert "Grouped callout" in md
        assert "Notes: Remember to mention EMEA growth." in md
        assert "99" not in md

    def test_corrupt_pptx_falls_back_to_anydoc(self) -> None:
        with patch(
            "app.utils.local_document_parser.anydoc.to_markdown_bytes", return_value="fallback"
        ) as mock:
            result = extract_office_document(b"not a zip", ".pptx")

        assert result == "fallback"
        mock.assert_called_once()


@pytest.mark.unit
class TestXlsxExtraction:
    def test_extracts_sheets_rgb_and_theme_fills_and_comments(self) -> None:
        """Workbook sheets, solid RGB + theme colors, empty colored cells, and comments are preserved."""
        workbook = (
            f'<workbook xmlns="{_XL_NS}" xmlns:r="{_R_NS}">'
            '<sheets><sheet name="Maze" sheetId="1" r:id="rId1"/>'
            '<sheet name="Data" sheetId="2" r:id="rId2"/></sheets></workbook>'
        )
        wb_rels = (
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
            "</Relationships>"
        )
        theme = (
            f'<a:theme xmlns:a="{_A_NS}"><a:themeElements><a:clrScheme name="T">'
            '<a:dk1><a:srgbClr val="000000"/></a:dk1>'
            '<a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
            '<a:dk2><a:srgbClr val="000000"/></a:dk2>'
            '<a:lt2><a:srgbClr val="FFFFFF"/></a:lt2>'
            '<a:accent1><a:srgbClr val="4285F4"/></a:accent1>'
            '<a:accent2><a:srgbClr val="EA4335"/></a:accent2>'
            "</a:clrScheme></a:themeElements></a:theme>"
        )
        styles = (
            f'<styleSheet xmlns="{_XL_NS}">'
            "<fills>"
            '<fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFFFFFFF"/></patternFill></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFF478A7"/></patternFill></fill>'
            '<fill><patternFill patternType="solid"><fgColor theme="5"/></patternFill></fill>'
            "</fills>"
            "<cellXfs>"
            '<xf fillId="0"/>'
            '<xf fillId="1"/>'
            '<xf fillId="2" applyFill="1"/>'
            '<xf fillId="3" applyFill="1"/>'
            "</cellXfs></styleSheet>"
        )
        shared = (
            f'<sst xmlns="{_XL_NS}">'
            "<si><t>START</t></si>"
            "<si><r><t>Rich </t></r><r><t>Alert</t></r></si>"
            "</sst>"
        )
        sheet1 = (
            f'<worksheet xmlns="{_XL_NS}"><sheetData>'
            '<row r="1"><c r="A1" s="1" t="s"><v>0</v></c><c r="B1" s="2"/></row>'
            '<row r="2"><c r="A2" s="3" t="s"><v>1</v></c><c r="B2" t="inlineStr"><is><t>END</t></is></c></row>'
            "</sheetData></worksheet>"
        )
        sheet1_rels = (
            f'<Relationships xmlns="{_PKG_REL_NS}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="../comments1.xml"/>'
            "</Relationships>"
        )
        comments1 = (
            f'<comments xmlns="{_XL_NS}"><commentList>'
            '<comment ref="B1"><text><r><t>Pink wall</t></r></text></comment>'
            "</commentList></comments>"
        )
        sheet2 = (
            f'<worksheet xmlns="{_XL_NS}"><sheetData>'
            '<row r="1"><c r="A1"><v>2024.0</v></c><c r="B1"><v>3.14</v></c><c r="C1" t="b"><v>1</v></c></row>'
            "</sheetData></worksheet>"
        )
        data = _build_zip(
            {
                "xl/workbook.xml": workbook,
                "xl/_rels/workbook.xml.rels": wb_rels,
                "xl/theme/theme1.xml": theme,
                "xl/styles.xml": styles,
                "xl/sharedStrings.xml": shared,
                "xl/worksheets/sheet1.xml": sheet1,
                "xl/worksheets/_rels/sheet1.xml.rels": sheet1_rels,
                "xl/comments1.xml": comments1,
                "xl/worksheets/sheet2.xml": sheet2,
            }
        )

        md = extract_office_document(data, ".xlsx")

        assert "## Sheet: Maze" in md
        assert "| START | [bg:#F478A7] |" in md
        assert "| Rich Alert [bg:#EA4335] | END |" in md
        assert "Comments:\n- B1: Pink wall" in md
        assert "## Sheet: Data" in md
        assert "| 2024 | 3.14 | TRUE |" in md
        assert "[bg:#FFFFFF]" not in md

    def test_bounds_excessive_empty_colored_cells(self) -> None:
        """Sheets with thousands of empty colored cells stay crisp by skipping empty-cell tags."""
        styles = (
            f'<styleSheet xmlns="{_XL_NS}">'
            '<fills><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FF123456"/></patternFill></fill></fills>'
            '<cellXfs><xf fillId="0"/><xf fillId="1" applyFill="1"/></cellXfs></styleSheet>'
        )
        empty_rows = "".join(
            f'<row r="{i}"><c r="A{i}" s="1"/></row>'
            for i in range(2, _MAX_EMPTY_COLORED_CELLS + 5)
        )
        sheet = (
            f'<worksheet xmlns="{_XL_NS}"><sheetData>'
            '<row r="1"><c r="A1" s="1" t="inlineStr"><is><t>Header</t></is></c></row>'
            f"{empty_rows}"
            "</sheetData></worksheet>"
        )
        data = _build_zip({"xl/styles.xml": styles, "xl/worksheets/sheet1.xml": sheet})

        md = extract_office_document(data, ".xlsx")

        assert "Header [bg:#123456]" in md
        assert md.count("[bg:#123456]") == 1

    def test_non_ooxml_suffix_delegates_to_anydoc(self) -> None:
        with patch(
            "app.utils.local_document_parser.anydoc.to_markdown_bytes",
            return_value="| a |\n| --- |",
        ) as mock:
            result = extract_office_document(b"a\n1\n", ".csv")

        assert result == "| a |\n| --- |"
        mock.assert_called_once()

    def test_corrupt_xlsx_falls_back_to_anydoc(self) -> None:
        with patch(
            "app.utils.local_document_parser.anydoc.to_markdown_bytes", return_value="fallback"
        ) as mock:
            result = extract_office_document(b"corrupt", ".xlsx")

        assert result == "fallback"
        mock.assert_called_once()
