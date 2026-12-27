"""Skill Discovery Service - Generate available skills text for agent prompts.

Implements the "progressive disclosure" model from the Agent Skills spec:
name/description/location injected into the prompt, full SKILL.md and
referenced files read on-demand via read/bash. Two sources merge into one
"Available Skills:" listing: built-in skills (shipped in the repo, loaded
into process memory, NOT in Postgres) and user/system skills (installed per
user, Postgres via get_skills_for_agent()).

Not cached here: builtins must reflect each deploy immediately, and user skills
are already cached (and invalidated on write) inside get_skills_for_agent.
"""

from app.agents.skills.models import Skill
from app.agents.skills.registry import get_skills_for_agent
from app.agents.workspace.paths import WORKSPACE_ROOT
from app.agents.workspace.skill_loader import load_builtin_skills
from app.agents.workspace.system_files import builtin_skill_rel_path
from app.constants.log_tags import LogTag
from app.constants.skills import EXECUTOR_SUBAGENT_ID
from app.utils.general_utils import clip_text
from shared.py.wide_events import SkillContext, log

_SKILL_DESC_MAX_CHARS = 100


def _builtin_entries(agent_name: str) -> list[tuple[str, str, str]]:
    """Return (name, description, location) for builtins targeting agent_name.

    Builtins are not stored in Postgres, so get_skills_for_agent never returns
    them — surfaced straight from process memory instead. The location
    mirrors what storage.sessions.skills materializes on JuiceFS, so the
    agent's read(location) actually resolves.
    """
    entries: list[tuple[str, str, str]] = []
    for skill in load_builtin_skills():
        if skill.subagent_id != agent_name:
            continue
        # Same helper the materializer uses, so read() matches the disk file.
        location = f"{WORKSPACE_ROOT}/{builtin_skill_rel_path(skill)}"
        entries.append((skill.name, skill.description, location))
    return entries


async def get_available_skills_text(
    user_id: str,
    agent_name: str,
) -> str:
    """Generate plain text skills listing for injection into agent system prompt.

    Merges builtin skills (process memory) with user/system skills (Postgres)
    for agent_name. Each entry includes a location the read tool can open.
    """
    log.set(user_id=user_id, agent_name=agent_name, skill=SkillContext(operation="get"))

    # Only the executor needs builtins merged here: activated integrations
    # already get theirs via system_docs.integration_skills_block, so merging
    # there too would list them twice. Fetch first so a database hiccup can't hide them.
    builtins = _builtin_entries(agent_name) if agent_name == EXECUTOR_SUBAGENT_ID else []
    try:
        user_skills = await get_skills_for_agent(user_id, agent_name)
    except Exception as e:
        log.warning(
            f"{LogTag.SKILLS} Failed to load user skills",
            agent_name=agent_name,
            error_type=type(e).__name__,
            error=str(e),
        )
        user_skills = []

    if not builtins and not user_skills:
        return ""

    log.set_ns("skill", result_count=len(builtins) + len(user_skills))
    return _format_skills(builtins, user_skills)


_ALREADY_INJECTED_SKILLS = frozenset({"tracked-todo-working-memory"})


def _format_skills(builtins: list[tuple[str, str, str]], user_skills: list[Skill]) -> str:
    """Format builtin + user skills as compact 1-line entries preserving Location: <path>."""
    lines = ["Available Skills:"]

    for name, description, location in builtins:
        short_desc = clip_text(" ".join(description.split()), _SKILL_DESC_MAX_CHARS)
        suffix = (
            " (already in prompt when tracked-todo tools active; skip reading)"
            if name in _ALREADY_INJECTED_SKILLS
            else ""
        )
        lines.append(f"- {name}: {short_desc}{suffix} | Location: {location}")

    for skill in user_skills:
        location = f"{skill.vfs_path}/SKILL.md"
        short_desc = clip_text(" ".join((skill.description or "").split()), _SKILL_DESC_MAX_CHARS)
        extra_files = [f for f in (skill.files or []) if f != "SKILL.md"]
        extra = f" [files: {', '.join(extra_files[:10])}]" if extra_files else ""
        lines.append(f"- {skill.name}: {short_desc}{extra} | Location: {location}")

    return "\n".join(lines)
