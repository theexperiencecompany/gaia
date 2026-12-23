"""Unit tests for app/models/composio_schemas/asana.py."""

from pydantic import ValidationError
import pytest

from app.models.composio_schemas.asana import AsanaTaskCreatedPayload
from tests.helpers import unchecked


class TestAsanaTaskCreatedPayload:
    # Field set verified against Composio triggers_types API (2026-08).
    def test_valid_full(self):
        m = AsanaTaskCreatedPayload(
            created_at="2025-01-01T00:00:00Z",
            project_gid="1213430481840948",
            task_gid="1213430481840949",
            user_gid="1200000000000001",
        )
        assert m.project_gid == "1213430481840948"
        assert m.task_gid == "1213430481840949"
        assert m.user_gid == "1200000000000001"

    def test_valid_minimal(self):
        m = AsanaTaskCreatedPayload()
        assert m.task_gid is None

    def test_wrong_type_project_gid(self):
        with pytest.raises(ValidationError):
            unchecked(AsanaTaskCreatedPayload)(project_gid=123)


# ---------------------------------------------------------------------------
# todoist trigger payloads
# ---------------------------------------------------------------------------
