"""Linear tool Pydantic models for input validation."""

from typing import Literal

from pydantic import Field

from app.models.wire_models import WireModel

PRIORITY_DESCRIPTION = "Priority: 0=none, 1=urgent, 2=high, 3=medium, 4=low"

LinearPriorityName = Literal["urgent", "high", "medium", "low", "none"]


class ResolveContextInput(WireModel):
    """Input for resolving fuzzy names to Linear IDs."""

    team_name: str | None = Field(
        default=None,
        description="Partial team name to fuzzy match (e.g., 'eng' for 'Engineering')",
    )
    user_name: str | None = Field(
        default=None,
        description="Partial user name to fuzzy match",
    )
    label_names: list[str] | None = Field(
        default=None,
        description="Partial label names to fuzzy match",
    )
    project_name: str | None = Field(
        default=None,
        description="Partial project name to fuzzy match",
    )
    state_name: str | None = Field(
        default=None,
        description="Partial state name to match (requires team context)",
    )
    team_id: str | None = Field(
        default=None,
        description="Team ID for state resolution (if state_name provided)",
    )


class GetMyTasksInput(WireModel):
    """Input for getting current user's assigned issues."""

    filter: Literal["all", "open", "today", "this_week", "overdue", "high_priority"] | None = Field(
        default="all",
        description="Filter for issues: 'all'/'open', 'today' (due today), 'this_week', 'overdue', 'high_priority' (P1/P2)",
    )
    include_completed: bool = Field(
        default=False,
        description="Whether to include completed issues",
    )
    limit: int = Field(
        default=20,
        le=100,
        description="Maximum number of issues to return",
    )


class SearchIssuesInput(WireModel):
    """Input for searching issues with natural language or structured filters."""

    query: str = Field(
        default="",
        description="Search query (searches title, description, and comments). Omit or leave empty to list issues matching the filters.",
    )
    team_id: str | None = Field(
        default=None,
        description="Filter by team ID",
    )
    state_filter: (
        Literal["open", "backlog", "unstarted", "started", "completed", "canceled"] | None
    ) = Field(
        default=None,
        description="Filter by state type ('open' matches all non-completed/non-canceled states)",
    )
    assignee_id: str | None = Field(
        default=None,
        description="Filter by assignee user ID",
    )
    priority_filter: LinearPriorityName | None = Field(
        default=None,
        description="Filter by priority level",
    )
    created_after: str | None = Field(
        default=None,
        description="Filter to issues created after this date (ISO format: YYYY-MM-DD)",
    )
    limit: int = Field(
        default=20,
        le=100,
        description="Maximum number of issues to return",
    )


class GetIssueFullContextInput(WireModel):
    """Input for getting complete issue context."""

    issue_id: str | None = Field(
        default=None,
        description="Issue UUID",
    )
    issue_identifier: str | None = Field(
        default=None,
        description="Issue identifier (e.g., 'ENG-123')",
    )


class CreateIssueSubItem(WireModel):
    """Sub-issue to create along with parent issue."""

    title: str = Field(
        ...,
        description="Title of the sub-issue",
    )
    description: str | None = Field(
        default=None,
        description="Description (markdown supported)",
    )
    assignee_id: str | None = Field(
        default=None,
        description="Assignee user ID",
    )
    priority: int | None = Field(
        default=None,
        ge=0,
        le=4,
        description=PRIORITY_DESCRIPTION,
    )


class CreateIssueInput(WireModel):
    """Input for creating an issue with full field support."""

    # Required fields
    team_id: str = Field(
        ...,
        description="UUID of the team. Use RESOLVE_CONTEXT to get team_id from team name.",
    )
    title: str = Field(
        ...,
        description="Title of the issue",
    )

    # Optional fields
    description: str | None = Field(
        default=None,
        description="Detailed description (markdown supported)",
    )
    assignee_id: str | None = Field(
        default=None,
        description="UUID of assignee. Use RESOLVE_CONTEXT to get user_id from name.",
    )
    priority: int | None = Field(
        default=0,
        ge=0,
        le=4,
        description=PRIORITY_DESCRIPTION,
    )
    state_id: str | None = Field(
        default=None,
        description="UUID of workflow state. Use RESOLVE_CONTEXT with team_id to get state_id.",
    )
    label_ids: list[str] | None = Field(
        default=None,
        description="List of label UUIDs. Use RESOLVE_CONTEXT to get label_ids from names.",
    )
    project_id: str | None = Field(
        default=None,
        description="UUID of project. Use RESOLVE_CONTEXT to get project_id from name.",
    )
    cycle_id: str | None = Field(
        default=None,
        description="UUID of cycle/sprint. Use GET_ACTIVE_SPRINT to get cycle_id.",
    )
    due_date: str | None = Field(
        default=None,
        description="Due date in ISO format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ",
    )
    estimate: int | None = Field(
        default=None,
        ge=0,
        description="Estimate points (team-specific scale: 1, 2, 3, 5, 8 etc.)",
    )
    parent_id: str | None = Field(
        default=None,
        description="UUID of parent issue to create this as a sub-issue",
    )

    # Sub-issues to create
    sub_issues: list[CreateIssueSubItem] | None = Field(
        default=None,
        description="Sub-issues to create under this issue (max 10)",
        max_length=10,
    )


class SubIssueItem(WireModel):
    """Single sub-issue definition for batch creation."""

    title: str = Field(
        ...,
        description="Title of the sub-issue",
    )
    description: str | None = Field(
        default=None,
        description="Description (markdown supported)",
    )
    assignee_id: str | None = Field(
        default=None,
        description="Assignee user ID",
    )
    priority: int | None = Field(
        default=None,
        ge=0,
        le=4,
        description=PRIORITY_DESCRIPTION,
    )


class CreateSubIssuesInput(WireModel):
    """Input for batch creating sub-issues under a parent."""

    parent_issue_id: str | None = Field(
        default=None,
        description="Parent issue UUID",
    )
    parent_identifier: str | None = Field(
        default=None,
        description="Parent issue identifier (e.g., 'ENG-123')",
    )
    sub_issues: list[SubIssueItem] = Field(
        ...,
        description="List of sub-issues to create (max 10)",
        max_length=10,
    )


class CreateIssueRelationInput(WireModel):
    """Input for creating issue relationships."""

    issue_id: str = Field(
        ...,
        description="Source issue UUID",
    )
    related_issue_id: str = Field(
        ...,
        description="Target issue UUID",
    )
    relation_type: Literal["blocks", "is_blocked_by", "relates_to", "duplicates"] = Field(
        ...,
        description="Type of relationship between issues",
    )


class GetIssueActivityInput(WireModel):
    """Input for getting issue change history."""

    issue_id: str | None = Field(
        default=None,
        description="Issue UUID",
    )
    issue_identifier: str | None = Field(
        default=None,
        description="Issue identifier (e.g., 'ENG-123')",
    )
    limit: int = Field(
        default=10,
        le=100,
        description="Maximum number of history entries to return",
    )


class GetActiveSprintInput(WireModel):
    """Input for getting current/active cycle context."""

    team_id: str | None = Field(
        default=None,
        description="Team ID to get active sprint for. If None, returns for all teams.",
    )
    issues_per_state_limit: int = Field(
        default=3,
        le=50,
        description="Maximum issues to return per state category (default: 3, max: 50)",
    )


class BulkUpdateIssuesInput(WireModel):
    """Input for batch updating multiple issues."""

    issue_ids: list[str] = Field(
        ...,
        description="List of issue UUIDs to update",
    )
    state_id: str | None = Field(
        default=None,
        description="New state ID to set",
    )
    priority: int | None = Field(
        default=None,
        ge=0,
        le=4,
        description="New priority to set",
    )
    assignee_id: str | None = Field(
        default=None,
        description="New assignee user ID",
    )
    cycle_id: str | None = Field(
        default=None,
        description="Cycle ID to add issues to (use empty string to remove from cycle)",
    )
    project_id: str | None = Field(
        default=None,
        description="Project ID to move issues to (use empty string to remove from project)",
    )
    labels_to_add: list[str] | None = Field(
        default=None,
        description="Label IDs to add to issues",
    )
    labels_to_remove: list[str] | None = Field(
        default=None,
        description="Label IDs to remove from issues",
    )


class GetNotificationsInput(WireModel):
    """Input for getting user notifications."""

    include_read: bool = Field(
        default=False,
        description="Whether to include already-read notifications",
    )
    limit: int = Field(
        default=20,
        le=100,
        description="Maximum number of notifications to return",
    )


class GetWorkspaceContextInput(WireModel):
    """Input for getting full workspace context (no parameters needed)."""
