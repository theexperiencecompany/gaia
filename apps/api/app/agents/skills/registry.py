"""
Skill Registry - repository-backed CRUD for installed skills.

Tracks which skills are installed per user, their VFS paths, and whether they're
enabled/disabled. The actual skill content lives in VFS; the skills table
stores the index (see SkillsRepository). System skills have no owner.

Caching: get_skills_for_agent is cached in Redis (12h TTL). Write operations
(install/uninstall/enable/disable) invalidate both the per-agent user skills cache
and the composed skills text cache.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from app.agents.skills.models import Skill, SkillSource, SkillUpdate
from app.agents.skills.target_integration import (
    subagent_integration_id,
    target_integration_id,
)
from app.constants.cache import (
    USER_SKILLS_CACHE_KEY,
    USER_SKILLS_CACHE_TTL,
)
from app.constants.log_tags import LogTag
from app.constants.skills import EXECUTOR_SUBAGENT_ID
from app.db.repositories.skills import skill_repository
from app.decorators.caching import Cacheable, CacheInvalidator
from app.utils.errors import AppError
from shared.py.wide_events import SkillContext, log

# Invalidation patterns for write operations — clears all agent variants for the user
_SKILLS_INVALIDATION_PATTERNS = [
    "skills:user:{user_id}:agent:*",
]


@dataclass
class SkillInstallRequest:
    """Everything install_skill needs to register a skill."""

    user_id: str
    name: str
    description: str
    #: The integration whose agent runs the skill; None for the executor.
    integration_id: str | None
    vfs_path: str
    source: SkillSource
    source_url: str | None = None
    body_content: str | None = None
    files: list[str] | None = None
    license_name: str | None = None
    compatibility: str | None = None
    metadata: dict[str, str] | None = None
    allowed_tools: list[str] | None = None


def _skills_invalidation_keys_for_request(
    _func_name: str, request: SkillInstallRequest
) -> list[str]:
    """Resolve user_id from the request: install_skill's single request-object arg breaks key_patterns' flat binding."""
    return [pattern.format(user_id=request.user_id) for pattern in _SKILLS_INVALIDATION_PATTERNS]


async def ensure_skill_name_available(user_id: str, name: str) -> None:
    """Raise AppError 409 when the user already has a skill with this name, on any target.

    SKILL.md is stored at /skills/{user_id}/{name}, so the name is the skill's identity on
    disk; installers call this before writing, or a clash would overwrite the existing file.
    """
    existing = await skill_repository.find_by_name(user_id, name)
    if existing:
        raise AppError(
            message=f"A skill named '{name}' already exists (for {existing.target}).",
            why="Skill names are unique per user.",
            fix="Update the existing skill, uninstall it first, or use a different name.",
            status_code=409,
        )


@CacheInvalidator(key_generator=_skills_invalidation_keys_for_request)
async def install_skill(request: SkillInstallRequest) -> Skill:
    """Register a newly installed skill; the installer has already claimed the name.

    Called only after ensure_skill_name_available, which must run before SKILL.md is written.
    """
    log.set(
        user_id=request.user_id,
        skill=SkillContext(operation="install", skill_name=request.name),
    )

    skill = Skill(
        id=str(uuid4()),
        user_id=request.user_id,
        name=request.name,
        description=request.description,
        integration_id=request.integration_id,
        license=request.license_name,
        compatibility=request.compatibility,
        metadata=request.metadata or {},
        allowed_tools=request.allowed_tools or [],
        vfs_path=request.vfs_path,
        source=request.source,
        source_url=request.source_url,
        body_content=request.body_content,
        files=request.files or [],
        enabled=True,
        installed_at=datetime.now(UTC),
    )

    await skill_repository.create(skill)

    log.info(
        f"{LogTag.SKILLS} Installed skill for user",
        skill_name=request.name,
        user_id=request.user_id,
        target=skill.target,
        source=request.source.value,
    )
    return skill


@CacheInvalidator(key_patterns=_SKILLS_INVALIDATION_PATTERNS)
async def uninstall_skill(user_id: str, skill_id: str) -> bool:
    """Remove a skill from the registry. Does NOT delete VFS files — caller cleans up."""
    log.set(user_id=user_id, skill=SkillContext(operation="delete", skill_id=skill_id))
    deleted = await skill_repository.delete_for_user(skill_id, user_id)
    log.set_ns("skill", success=deleted)
    if deleted:
        log.info(f"{LogTag.SKILLS} Uninstalled skill", skill_id=skill_id, user_id=user_id)
    return deleted


async def get_skill(user_id: str, skill_id: str) -> Skill | None:
    """Get a single installed skill by ID."""
    return await skill_repository.get_for_user(skill_id, user_id)


async def get_skill_by_name(user_id: str, skill_name: str) -> Skill | None:
    """Get an installed skill by name; a name is unique per user."""
    return await skill_repository.find_by_name(user_id, skill_name)


async def list_skills(
    user_id: str,
    target: str | None = None,
    enabled_only: bool = False,
) -> list[Skill]:
    """List installed skills for a user (optionally by target / enabled-only)."""
    if target is None:
        return await skill_repository.list_for_user(user_id, enabled_only=enabled_only)
    return await skill_repository.list_on(
        user_id, target_integration_id(target), enabled_only=enabled_only
    )


@Cacheable(key_pattern=USER_SKILLS_CACHE_KEY, ttl=USER_SKILLS_CACHE_TTL)
async def get_skills_for_agent(user_id: str, agent_name: str) -> list[Skill]:
    """Get all enabled skills available to a specific agent.

    Returns skills run under the integration whose agent agent_name is, or the executor's.
    Includes both user skills and system skills. Cached in Redis (12h TTL),
    invalidated on install/uninstall/enable/disable.
    """
    log.set(user_id=user_id, agent_name=agent_name, skill=SkillContext(operation="get"))
    integration_id = subagent_integration_id(agent_name)
    if integration_id is None and agent_name != EXECUTOR_SUBAGENT_ID:
        # A built-in or custom MCP agent: skills are scoped to the executor or an integration.
        log.set_ns("skill", result_count=0)
        return []
    skills = await skill_repository.for_agent(user_id, integration_id)
    log.set_ns("skill", result_count=len(skills))
    return skills


@CacheInvalidator(key_patterns=_SKILLS_INVALIDATION_PATTERNS)
async def enable_skill(user_id: str, skill_id: str) -> bool:
    return await skill_repository.set_enabled(user_id, skill_id, True)


@CacheInvalidator(key_patterns=_SKILLS_INVALIDATION_PATTERNS)
async def disable_skill(user_id: str, skill_id: str) -> bool:
    """Disable a skill without uninstalling."""
    return await skill_repository.set_enabled(user_id, skill_id, False)


@CacheInvalidator(key_patterns=_SKILLS_INVALIDATION_PATTERNS)
async def update_skill(user_id: str, skill_id: str, update: SkillUpdate) -> Skill | None:
    """Patch metadata fields on an existing skill and return the updated record.

    Always stamps updated_at. Scoped to {id, user_id} so a user can only
    edit their own skills. Returns None if no matching skill exists.
    """
    log.set(user_id=user_id, skill=SkillContext(skill_id=skill_id))
    updated = await skill_repository.patch(user_id, skill_id, update=update)
    log.set_ns("skill", success=updated is not None)
    if updated is not None:
        log.info(f"{LogTag.SKILLS} Updated skill", skill_id=skill_id, user_id=user_id)
    return updated
