"""Load the heavy third-party libraries before coverage starts tracing.

A pytest plugin (-p tests.preload_libraries, before -p pytest_cov). The tracer
is called for every function a library runs while it is imported, to record
nothing: only app/ is measured. With these loaded first, four workers started
in 37 s instead of 94 s and the same 65,932 app lines were recorded.
Nothing here may import app or shared: their import-time lines would be lost.
"""

from importlib import import_module

LIBRARIES = (
    "PIL.Image",
    "aio_pika",
    "arq",
    "botocore.session",
    "bs4",
    "cloudinary",
    "composio",
    "crawl4ai",
    "dodopayments",
    "e2b",
    "fastapi",
    "google.genai",
    "json_schema_to_pydantic",
    "langchain_core.messages",
    "langchain_openai",
    "langfuse",
    "langgraph.graph",
    "livekit.api",
    "lxml.html",
    "numpy",
    "openai",
    "openrouter",
    "opentelemetry.sdk.trace",
    "playwright.async_api",
    "posthog",
    "pymupdf",
    "pypdf",
    "sentry_sdk",
    "sqlalchemy.ext.asyncio",
    "workos",
)

for library in LIBRARIES:
    import_module(library)
