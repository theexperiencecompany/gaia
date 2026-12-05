"""Unit tests for app.agents.skills.discovery.get_available_skills_text.

Mocks only get_skills_for_agent (the database boundary) and load_builtin_skills
(process-memory but data-dependent) — the real merge/format/fallback logic
under test is untouched.
"""

from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.agents.skills.discovery import get_available_skills_text
from app.agents.workspace.paths import WORKSPACE_ROOT
from app.agents.workspace.skill_loader import BuiltinSkill
from app.agents.workspace.system_files import builtin_skill_rel_path

_GET_SKILLS_FOR_AGENT = "app.agents.skills.discovery.get_skills_for_agent"
_LOAD_BUILTIN_SKILLS = "app.agents.skills.discovery.load_builtin_skills"
_CACHE_GET = "app.decorators.caching.get_cache"
_CACHE_SET = "app.decorators.caching.set_cache"


def _builtin(**overrides) -> BuiltinSkill:
    base: dict[str, Any] = {
        "slug": "test-skill",
        "name": "Test Skill",
        "description": "does a thing",
        "target": "executor",
        "subagent_id": "executor",
        "body": "# Test Skill\nDo the thing.",
    }
    base.update(overrides)
    return BuiltinSkill(**base)


class TestRegistryFailureFallback:
    """The registry lookup failing must degrade to builtins-only text, not propagate, and must not disappear silently either."""

    async def test_registry_failure_falls_back_to_builtins_only_and_logs(self):
        user_id = f"user-{uuid4()}"
        with (
            patch(_LOAD_BUILTIN_SKILLS, return_value=(_builtin(),)),
            patch(
                _GET_SKILLS_FOR_AGENT,
                new_callable=AsyncMock,
                side_effect=RuntimeError("database connection reset"),
            ),
            patch("app.agents.skills.discovery.log") as mock_log,
        ):
            result = await get_available_skills_text(user_id, "executor")

        assert "Test Skill" in result
        assert "does a thing" in result
        mock_log.warning.assert_called_once()
        kwargs = mock_log.warning.call_args.kwargs
        assert "database connection reset" in kwargs.get("error", ""), (
            f"the swallowed exception must be named in the log, got: {kwargs}"
        )

    async def test_registry_failure_with_no_builtins_returns_empty_string(self):
        """A non-executor agent has no merged builtins; if the registry also fails there is nothing to show, and that must not raise."""
        user_id = f"user-{uuid4()}"
        with (
            patch(
                _GET_SKILLS_FOR_AGENT,
                new_callable=AsyncMock,
                side_effect=RuntimeError("database down"),
            ),
            patch("app.agents.skills.discovery.log"),
        ):
            result = await get_available_skills_text(user_id, "gmail_agent")

        assert result == ""


class TestSuccessfulMerge:
    async def test_executor_merges_builtins_and_user_skills(self):
        from app.agents.skills.models import Skill

        user_id = f"user-{uuid4()}"
        user_skill = Skill(
            id="sk_1",
            user_id=user_id,
            name="my-installed-skill",
            description="installed by the user",
            target="executor",
            license=None,
            compatibility=None,
            metadata={},
            allowed_tools=[],
            body_content="body",
            vfs_path="/skills/my-installed-skill",
            enabled=True,
            source="github",
            source_url=None,
            files=["SKILL.md"],
        )
        with (
            patch(_LOAD_BUILTIN_SKILLS, return_value=(_builtin(),)),
            patch(
                _GET_SKILLS_FOR_AGENT,
                new_callable=AsyncMock,
                return_value=[user_skill],
            ),
        ):
            result = await get_available_skills_text(user_id, "executor")

        assert "Test Skill" in result
        assert "my-installed-skill" in result

    async def test_no_skills_at_all_returns_empty_string(self):
        user_id = f"user-{uuid4()}"
        with (
            patch(_LOAD_BUILTIN_SKILLS, return_value=()),
            patch(_GET_SKILLS_FOR_AGENT, new_callable=AsyncMock, return_value=[]),
        ):
            result = await get_available_skills_text(user_id, "executor")

        assert result == ""

    async def test_non_executor_agent_does_not_merge_builtins(self):
        """Integration subagents get their builtins from a different code path (system_docs.integration_skills_block); merging here too would list them twice."""
        user_id = f"user-{uuid4()}"
        with (
            patch(_LOAD_BUILTIN_SKILLS, return_value=(_builtin(),)),
            patch(_GET_SKILLS_FOR_AGENT, new_callable=AsyncMock, return_value=[]),
        ):
            result = await get_available_skills_text(user_id, "gmail_agent")

        assert result == ""


class TestBuiltinsAreAlwaysFresh:
    @pytest.mark.regression
    async def test_builtin_added_after_first_call_appears_in_next_call(self):
        """A deployed builtin must reach the next call's prompt, so the listing is never cached."""
        user_id = f"user-{uuid4()}"
        old = _builtin()
        new = _builtin(slug="gaia-integrations", name="gaia-integrations")
        # A dict-backed stand-in at the Redis seam: the unit tier fences Redis reads to
        # None, which would make any cache a no-op and let a reintroduced @Cacheable pass.
        store: dict[str, object] = {}

        async def fake_get(key: str, model: object = None) -> object:
            return store.get(key)

        async def fake_set(key: str, value: object, ttl: int, model: object = None) -> bool:
            store[key] = value
            return True

        with (
            patch(_CACHE_GET, side_effect=fake_get),
            patch(_CACHE_SET, side_effect=fake_set),
            patch(_LOAD_BUILTIN_SKILLS, return_value=(old,)),
            patch(_GET_SKILLS_FOR_AGENT, new_callable=AsyncMock, return_value=[]),
        ):
            first = await get_available_skills_text(user_id, "executor")
        with (
            patch(_CACHE_GET, side_effect=fake_get),
            patch(_CACHE_SET, side_effect=fake_set),
            patch(_LOAD_BUILTIN_SKILLS, return_value=(old, new)),
            patch(_GET_SKILLS_FOR_AGENT, new_callable=AsyncMock, return_value=[]),
        ):
            second = await get_available_skills_text(user_id, "executor")

        assert "gaia-integrations" not in first
        assert "gaia-integrations" in second
        assert f"{WORKSPACE_ROOT}/{builtin_skill_rel_path(new)}" in second
