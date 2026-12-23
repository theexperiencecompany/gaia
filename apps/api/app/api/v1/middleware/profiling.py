"""
Profiling middleware for performance monitoring using pyinstrument.

This module provides middleware for profiling HTTP requests with detailed call stack analysis.
Profiling is completely optional and must be explicitly enabled via environment variables.
"""

import random
from typing import Protocol, cast, override

from fastapi.responses import HTMLResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.config.settings import settings
from app.constants.log_tags import LogTag
from shared.py.wide_events import log


class SupportsProfiling(Protocol):
    """Just the pyinstrument Profiler surface this middleware uses.

    A local protocol, rather than the imported class, because pyinstrument is
    optional at runtime — naming the concrete type here would need an import that
    the except ImportError below exists to survive. stop returns object
    because the real one returns a Session this middleware discards.
    """

    def start(self) -> None: ...
    def stop(self) -> object: ...
    def output_html(self) -> str: ...
    def output_text(self) -> str: ...


# Import pyinstrument with fallback
PYINSTRUMENT_AVAILABLE = False
Profiler: type[SupportsProfiling] | None = None
try:
    from pyinstrument import Profiler as _Profiler

    Profiler = cast(type[SupportsProfiling], _Profiler)
    PYINSTRUMENT_AVAILABLE = True
    log.info(f"{LogTag.API} PyInstrument profiling available")
except ImportError:
    log.info(f"{LogTag.API} PyInstrument not available. Profiling will be disabled.")


class ProfilingMiddleware(BaseHTTPMiddleware):
    """Optional middleware to profile API requests with pyinstrument.

    Profiles when ENABLE_PROFILING=true, a request has ?profile=1, or random
    sampling hits (PROFILING_SAMPLE_RATE, default 0.1). Returns the report as
    HTML when active.
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self._log_startup_info()

    def _log_startup_info(self) -> None:
        """Log profiling configuration at startup."""
        if not PYINSTRUMENT_AVAILABLE:
            log.warning(
                f"{LogTag.API} PyInstrument profiling is not available (package not installed)"
            )
            return

        if settings.ENABLE_PROFILING:
            log.info(
                f"{LogTag.API} PyInstrument profiling enabled",
                sample_rate=settings.PROFILING_SAMPLE_RATE,
            )
        else:
            log.info(f"{LogTag.API} PyInstrument profiling disabled (ENABLE_PROFILING=false)")

    @override
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Check if profiling is available and enabled
        if not settings.ENABLE_PROFILING or not PYINSTRUMENT_AVAILABLE or Profiler is None:
            return await call_next(request)

        # Check if profiling is explicitly requested
        profiling_requested = request.query_params.get("profile", "").lower() in (
            "1",
            "true",
            "yes",
        )

        # Apply sampling rate for automatic profiling; a sampling coin-flip, not a secret
        should_profile = profiling_requested or (
            settings.PROFILING_SAMPLE_RATE > 0 and random.random() < settings.PROFILING_SAMPLE_RATE  # nosec: B311  # NOSONAR python:S2245
        )

        if not should_profile:
            return await call_next(request)

        # Configure and start profiler with basic configuration
        profiler = Profiler()

        try:
            profiler.start()
            response = await call_next(request)
            profiler.stop()

            # If profiling was explicitly requested via query param, return HTML report
            if profiling_requested:
                html_output = profiler.output_html()
                return HTMLResponse(html_output)
            # For sampled requests, log the actual profiling results and return normal response
            try:
                # Get text output for logging
                text_output = profiler.output_text()
                log.info(
                    f"{LogTag.API} Profiling Results",
                    method=request.method,
                    path=request.url.path,
                    profile_output=text_output,
                )
            except Exception as profile_error:
                log.warning(
                    f"{LogTag.API} Could not generate profiling output",
                    method=request.method,
                    path=request.url.path,
                    error_type=type(profile_error).__name__,
                    error=str(profile_error),
                )
                log.info(
                    f"{LogTag.API} Profiled request (output generation failed)",
                    method=request.method,
                    path=request.url.path,
                )
            return response

        except Exception as e:
            profiler.stop()
            log.exception(
                f"{LogTag.API} Profiling error",
                method=request.method,
                path=request.url.path,
                error_type=type(e).__name__,
                error=str(e),
            )
            # Always return the original response on error
            return await call_next(request)
