"""Shape and render the summaries produced for user-uploaded files.

generate_file_summary returns one of three shapes depending on the file type
(plain string for images/text, per-page models for documents). These helpers
normalize that into the (description, page_wise_summary) pair stored in Postgres
and render the human-readable <file>.summary.md sidecar.
"""

from typing import cast

from fastapi import HTTPException
from pydantic import BaseModel, TypeAdapter

from app.models.field_types import WireJsonObject
from app.models.files_models import DocumentSummaryModel, PageWiseSummary
from shared.py.wide_events import log

# Raw output of `generate_file_summary`.
GeneratedSummary = str | list[DocumentSummaryModel] | DocumentSummaryModel


def process_summary(summary: object) -> tuple[str, PageWiseSummary]:
    """Normalize a generated summary into (description, page_wise_summary).

    Typed object rather than GeneratedSummary so the trailing "unrecognized
    shape" branch stays a reachable safety net if that union ever grows a case
    this function isn't updated for, instead of silently becoming dead code.
    """
    if isinstance(summary, str):
        return summary, None
    if isinstance(summary, list):
        # cast: summary is typed object so the unrecognized-shape branch stays reachable.
        models = cast("list[DocumentSummaryModel]", summary)
        pages = [cast(WireJsonObject, page.model_dump(mode="json")) for page in models]
        description = "".join(page.summary for page in models)
        return description, pages
    if isinstance(summary, DocumentSummaryModel):
        return summary.summary, cast(WireJsonObject, summary.model_dump(mode="json"))

    log.error("[files] generator returned an unrecognized summary shape")
    raise HTTPException(status_code=400, detail="Invalid file description format")


class _PageData(BaseModel):
    """The extracted body of one summarised page."""

    page_number: object = "?"
    content: object = None


class _Page(BaseModel):
    """One page of a stored page-wise summary."""

    data: _PageData = _PageData()
    summary: str | None = None


_PAGES = TypeAdapter(list[_Page])


def render_summary_markdown(
    filename: str,
    content_type: str,
    description: str | None,
    page_wise_summary: PageWiseSummary,
) -> str:
    """Render a file's stored summary into the markdown sidecar body.

    Pure projection of the stored summary — the short description plus,
    when present, the per-page content/summaries. No recompute.
    """
    parts: list[str] = [f"# Summary: {filename}", "", f"- Type: `{content_type}`", ""]
    if description:
        parts += ["## Overview", "", description.strip(), ""]

    if isinstance(page_wise_summary, list):
        for page in _PAGES.validate_python(page_wise_summary):
            parts += [f"## Page {page.data.page_number}", ""]
            if page.summary:
                parts += [f"**Summary:** {page.summary.strip()}", ""]
            if page.data.content:
                parts += [str(page.data.content).strip(), ""]
    elif isinstance(page_wise_summary, dict):
        content = _Page.model_validate(page_wise_summary).data.content
        if content:
            parts += ["## Content", "", str(content).strip(), ""]

    return "\n".join(parts).rstrip() + "\n"
