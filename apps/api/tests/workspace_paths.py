"""The app's view of a file or folder a test made with plain Paths.

Kept apart from tests/helpers.py so a base revision without WorkspacePath still collects.
"""

from pathlib import Path

from app.services.storage.workspace_path import WorkspacePath


def in_workspace(path: Path) -> WorkspacePath:
    """Name a path the way the app does, with the folder it is in as the user's folder."""
    return WorkspacePath(path.parent) / path.name
