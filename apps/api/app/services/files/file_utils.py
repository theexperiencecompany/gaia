"""Document processing and summarization.

PDF/DOCX/XLSX/PPTX/CSV are extracted locally (no network call) via local_document_parser; scanned/image-based PDFs fall back to LlamaParse, which is the only path here that can OCR them. The default LLM summarizes images, text, and every extracted chunk, and summaries are embedded into Postgres (pgvector) for retrieval.
"""

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Union, cast

from langchain_core.messages import BaseMessage

from app.agents.llm.client import (
    ainvoke_llm,
    call_config,
    metered_config,
    resolve_model,
    with_llm_retry,
)
from app.agents.llm.exceptions import LLMNotConfiguredError
from app.agents.llm.image_codec import ImageCodec, InvalidImageError
from app.agents.llm.vision import describe_image
from app.agents.prompts.image_prompts import DOCUMENT_IMAGE_SUMMARY_PROMPT
from app.constants.files import (
    CSV_MIME,
    DOC_MIME,
    DOCX_MIME,
    EPUB_MIME,
    IMAGE_SUMMARY_NO_VISION_PROVIDER,
    LOCAL_EXTRACTION_TIMEOUT_SECONDS,
    MAX_CHUNK_CHARS,
    MAX_INDEXED_CHUNKS,
    OCR_EXTRACTION_TIMEOUT_SECONDS,
    ODP_MIME,
    ODS_MIME,
    ODT_MIME,
    PDF_MIME,
    PPTX_MIME,
    RTF_MIME,
    SUMMARY_LLM_MAX_CONCURRENCY,
    XLSX_MIME,
)
from app.constants.llm_ledger import DOCUMENT_CHUNK_LABEL
from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.models.files_models import DocumentPageModel, DocumentSummaryModel
from app.services.providers.provider_credentials_service import ProviderConfig, resolved_config
from app.utils import local_document_parser
from app.utils.exceptions import ProviderNotConfiguredError
from shared.py.wide_events import log

if TYPE_CHECKING:
    from llama_cloud_services import LlamaParse

_IMAGE_SUMMARY_UNAVAILABLE = "Image description could not be generated."
_SCANNED_PDF_NEEDS_OCR = (
    "{filename} is a scanned PDF and was not read: reading scanned pages needs OCR, "
    "which isn't set up on this GAIA instance. An admin can add a LlamaParse key "
    "in Settings → Providers & Tools."
)


def _chunk_markdown(markdown: str, max_chunk_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split flat Markdown into size-bounded chunks for summarization/embedding.

    MarkdownTextSplitter guarantees the size bound and prefers natural cut
    points (heading > paragraph > line > character) over arbitrary offsets.
    """
    from langchain_text_splitters import (  # noqa: PLC0415 -- the package __init__ pulls in nltk (~1s); only document uploads need it
        MarkdownTextSplitter,
    )

    splitter = MarkdownTextSplitter(chunk_size=max_chunk_chars, chunk_overlap=0)
    return splitter.split_text(markdown)


# Office-style formats all go through LlamaParse; the suffix tells it the codec.
_OFFICE_SUFFIX_BY_MIME: dict[str, str] = {
    DOCX_MIME: ".docx",
    DOC_MIME: ".doc",
    XLSX_MIME: ".xlsx",
    PPTX_MIME: ".pptx",
    CSV_MIME: ".csv",
    RTF_MIME: ".rtf",
    EPUB_MIME: ".epub",
    ODT_MIME: ".odt",
    ODS_MIME: ".ods",
    ODP_MIME: ".odp",
}


class DocumentProcessor:
    """Document processing and summarization: local extraction first, LlamaParse for OCR."""

    def __init__(self, user_id: str) -> None:
        """Initialize the document processor; the LlamaParse client is built lazily since only scanned/image-based PDFs need it as an OCR fallback.

        user_id is whose COGS this processor's LLM spend is attributed to, held here rather than passed through every branch since one upload fans out to a billable call per image/PDF page that must all name the same user.
        """
        self._parser: LlamaParse | None = None
        self.user_id = user_id
        self.llm = resolve_model()

    @property
    def parser(self) -> "LlamaParse":
        """LlamaCloud client for the saved LlamaParse key, constructed on first use.

        Raises ProviderNotConfiguredError when no key is saved or set in env.
        """
        if self._parser is None:
            config: ProviderConfig | None = resolved_config(CredentialProviderName.LLAMAPARSE)
            api_key = config.api_key if config else None
            if not api_key:
                raise ProviderNotConfiguredError("LlamaParse OCR has no API key")
            from llama_cloud_services import (  # noqa: PLC0415 -- ~0.7s SDK import; only the scanned-PDF OCR fallback needs it
                LlamaParse,
            )
            from llama_cloud_services.parse.utils import (  # noqa: PLC0415 -- same: deferred with LlamaParse
                ResultType,
            )

            self._parser = LlamaParse(
                result_type=ResultType.MD,
                api_key=api_key,
            )
        return self._parser

    @parser.setter
    def parser(self, value: "LlamaParse") -> None:
        self._parser = value

    async def process_file(
        self, file_content: bytes, content_type: str, filename: str
    ) -> Union[str, list[DocumentSummaryModel], DocumentSummaryModel]:
        """Process and summarize a file based on its content type."""
        log.set(filename=filename, content_type=content_type)
        try:
            if content_type.startswith("image/"):
                return await self.process_image(file_content)
            if content_type == PDF_MIME:
                return await self.process_doc(file_content)
            suffix = _OFFICE_SUFFIX_BY_MIME.get(content_type)
            if suffix is not None:
                return await self.process_office_document(file_content, suffix=suffix)
            if content_type.startswith("text/") or content_type == "application/json":
                return await self.process_text(file_content)
            ext = Path(filename).suffix.lower()
            return f"File of type {ext} (no content extraction available)"
        except ProviderNotConfiguredError:
            log.warning(f"{LogTag.TOOL} Scanned PDF skipped: no OCR provider", filename=filename)
            return _SCANNED_PDF_NEEDS_OCR.format(filename=filename)
        except Exception as e:
            log.error(
                f"{LogTag.TOOL} Failed to process file",
                filename=filename,
                error=str(e),
                error_type=type(e).__name__,
                exc_info=True,
            )
            return f"File processing failed for {filename}"

    async def process_image(self, image_data: bytes) -> str:
        """Summarize an uploaded image for retrieval.

        Runs on the same codec and vision call as every other image path, so the
        MIME the provider is told about is sniffed from the bytes rather than
        assumed: a PNG or WEBP upload used to be labelled image/jpeg, which
        the provider rejects outright.
        """
        try:
            inline = await ImageCodec.from_bytes(image_data)
        except InvalidImageError as e:
            log.error(
                f"{LogTag.TOOL} Failed to process image", error=str(e), error_type=type(e).__name__
            )
            return _IMAGE_SUMMARY_UNAVAILABLE

        try:
            description = await describe_image(
                inline.base64,
                inline.mime_type,
                prompt=DOCUMENT_IMAGE_SUMMARY_PROMPT,
                label="file_image_summary",
                user_id=self.user_id,
            )
        except LLMNotConfiguredError as e:
            # The upload still lands; the summary says plainly why it is blind.
            log.warning(f"{LogTag.TOOL} No vision provider for an uploaded image", error=str(e))
            return IMAGE_SUMMARY_NO_VISION_PROVIDER
        return description or _IMAGE_SUMMARY_UNAVAILABLE

    async def process_doc(self, data: bytes) -> list[DocumentSummaryModel]:
        """Parse a PDF into per-page chunks and summarize each with the default model.

        Classified first (pdf_inspector): text-based PDFs are extracted locally in one native call; scanned/image-based PDFs fall back to LlamaParse for OCR. Extraction errors propagate to the caller (process_file) instead of being swallowed here, matching process_text.
        """
        chunks = await self._extract_pdf_chunks(data)
        return await self._summarize_chunks(chunks)

    async def process_office_document(self, data: bytes, suffix: str) -> list[DocumentSummaryModel]:
        """Extract a DOCX/XLSX/PPTX/CSV file locally via anydoc and summarize each chunk."""
        markdown = await asyncio.wait_for(
            asyncio.to_thread(local_document_parser.extract_office_document, data, suffix),
            timeout=LOCAL_EXTRACTION_TIMEOUT_SECONDS,
        )
        chunks = _chunk_markdown(markdown)
        return await self._summarize_chunks(chunks)

    async def _extract_pdf_chunks(self, data: bytes) -> list[str]:
        """Extract PDF text locally when possible; fall back to LlamaParse for OCR.

        Local calls are synchronous CPU-bound native code, run on a thread to avoid blocking the event loop; a timeout bounds worst-case time (e.g. a decompression-bomb PDF), but the native call itself has no cooperative cancellation and keeps running in its thread past the timeout.
        """
        classification = await asyncio.wait_for(
            asyncio.to_thread(local_document_parser.classify_pdf, data),
            timeout=LOCAL_EXTRACTION_TIMEOUT_SECONDS,
        )
        if not classification.needs_ocr:
            return await asyncio.wait_for(
                asyncio.to_thread(local_document_parser.extract_pdf_pages, data),
                timeout=LOCAL_EXTRACTION_TIMEOUT_SECONDS,
            )

        return await asyncio.wait_for(
            self._extract_pdf_ocr(data),
            timeout=OCR_EXTRACTION_TIMEOUT_SECONDS,
        )

    async def _extract_pdf_ocr(self, data: bytes) -> list[str]:
        """OCR a scanned/image-based PDF via the LlamaParse cloud API."""
        result = await self.parser.aparse(
            file_path=data,
            extra_info={"file_name": "upload.pdf"},
        )
        if isinstance(result, list):
            result = result[0]
        md_documents = await result.aget_markdown_documents(split_by_page=True)
        return [doc.text for doc in md_documents]

    async def _summarize_chunks(self, chunks: list[str]) -> list[DocumentSummaryModel]:
        """Summarize extracted chunks with the default model for retrieval.

        Blank chunks are skipped, not summarized — a summary of nothing is hallucinated content in the index. At most MAX_INDEXED_CHUNKS are indexed; a trailing note entry records any truncation, and original chunk positions are preserved as page numbers.
        """
        numbered = [(i, chunk) for i, chunk in enumerate(chunks) if chunk.strip()]
        if not numbered:
            return []

        dropped = len(numbered) - MAX_INDEXED_CHUNKS
        if dropped > 0:
            log.set(
                indexed_chunks=MAX_INDEXED_CHUNKS,
                total_chunks=len(numbered),
                dropped_chunks=dropped,
            )
            log.info(f"{LogTag.TOOL} Document indexing truncated")
            numbered = numbered[:MAX_INDEXED_CHUNKS]

        # with_llm_retry adds the same transient-error retry every other LLM
        # call gets; max_concurrency keeps one big document from firing
        # hundreds of calls at once.
        summarized_chunks = await with_llm_retry(self.llm).abatch(
            inputs=[
                [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": f"""Provide a concise summary of the content in given text. Assume it is part of a document like a PDF or DOCX, and ensure the summary is relevant for semantic search and accurately describes the content.
                                Note: Only respond with the summary text, without any additional information or context.
                                CONTENT:{chunk}""",
                            },
                        ],
                    }
                ]
                for _, chunk in numbered
            ],
            config={
                **call_config(DOCUMENT_CHUNK_LABEL, metered_config(self.user_id)),
                "max_concurrency": SUMMARY_LLM_MAX_CONCURRENCY,
            },
        )

        summaries = [
            DocumentSummaryModel(
                data=DocumentPageModel(
                    page_number=position + 1,
                    content=chunk,
                ),
                summary=cast(BaseMessage, summarized).text,
            )
            for (position, chunk), summarized in zip(numbered, summarized_chunks, strict=True)
        ]
        if dropped > 0:
            note = (
                f"Note: only the first {MAX_INDEXED_CHUNKS} of {len(chunks)} sections of this "
                "document were indexed for search. The full file is available in the workspace."
            )
            summaries.append(
                DocumentSummaryModel(
                    data=DocumentPageModel(page_number=len(chunks) + 1, content=note),
                    summary=note,
                )
            )
        return summaries

    async def process_text(self, text_data: bytes) -> DocumentSummaryModel:
        """Process and summarize a text file."""
        try:
            text_content = text_data.decode("utf-8", errors="replace")

            summary = await self._generate_text_summary(
                text_content[:4000]
            )  # Limit to avoid token issues

            return DocumentSummaryModel(
                data=DocumentPageModel(
                    page_number=1,
                    content=text_content,
                ),
                summary=summary,
            )

        except Exception as e:
            log.error(
                f"{LogTag.TOOL} Failed to process text",
                error=str(e),
                error_type=type(e).__name__,
                exc_info=True,
            )
            raise

    async def _generate_text_summary(self, text: str) -> str:
        """Generate a summary for text content using the default LLM."""
        try:
            response = await ainvoke_llm(
                self.llm,
                [
                    {
                        "role": "system",
                        "content": "You are an expert document summarizer. Create concise summaries that capture key information.",
                    },
                    {
                        "role": "user",
                        "content": f"Summarize the following text in a concise way that preserves the most important information:\n\n{text}",
                    },
                ],
                label="file_text_summary",
                config=metered_config(self.user_id),
            )

            # ainvoke_llm is typed -> Any (its return shape varies by call
            # site); this call always resolves to a chat-model response message.
            return cast(BaseMessage, response).text.strip()

        except Exception as e:
            log.error(
                f"{LogTag.TOOL} Failed to generate summary",
                error=str(e),
                error_type=type(e).__name__,
                exc_info=True,
            )
            return "Summary could not be generated."


async def generate_file_summary(
    file_content: bytes, content_type: str, filename: str, *, user_id: str
) -> Union[str, list[DocumentSummaryModel], DocumentSummaryModel]:
    """Generate a description for a file based on its content type.

    Args:
        user_id: whose COGS the summarization spend is attributed to; required because this path runs one LLM call per image/PDF page, and an omitted id records that spend against nobody.
    """
    processor = DocumentProcessor(user_id=user_id)
    return await processor.process_file(
        file_content=file_content,
        content_type=content_type,
        filename=filename,
    )
