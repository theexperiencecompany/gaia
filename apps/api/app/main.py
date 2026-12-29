"""
Main module for the GAIA FastAPI application.

This module initializes and runs the FastAPI application.
"""

import app.loads_on_use  # isort: skip

import importlib
import time

from fastapi import FastAPI
import stackprinter

from app.config.sentry import init_sentry
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.core.app_factory import create_app
from app.load_on_use import load_metrics
from shared.py.wide_events import log

# Third-party patches hook into import on demand; importlib keeps `app` free for the ASGI app below.
importlib.import_module("app.patches")

# Create the FastAPI application
log.info(f"{LogTag.STARTUP} Starting application initialization...")
app_creation_start = time.time()
app: FastAPI = create_app()
load_metrics()
init_sentry()

# Rich ANSI tracebacks are for local terminals only — production emits structured JSON wide events
# and Sentry traces, so skipping stackprinter outside dev avoids importing numpy (~11 MB) at boot.
if settings.deployment.dev_tools:
    stackprinter.set_excepthook(style="darkbg2")

log.info(
    f"{LogTag.STARTUP} Application setup completed",
    duration_s=round(time.time() - app_creation_start, 3),
)
