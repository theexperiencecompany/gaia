"""Unit tests for the universal structural list slimmer, compaction integration, and bloat radar."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import ToolMessage
from langgraph.types import Command
import pytest

from app.agents.middleware import compaction as compaction_mod
from app.agents.middleware.compaction import (
    CompactionPolicy,
    ToolOutput,
    Workspace,
    WorkspaceCompactionMiddleware,
    compact_tool_output,
)
from app.agents.tools.execute.response_shaper import (
    MAX_PROSE_EXCERPT_CHARS,
    slim_records_for_preview,
    slim_structured_payload,
)
from app.agents.workspace.offload import locate_record_list, read_offload
from app.constants.summarization import (
    COMPACTION_LLM_DIGEST_MIN_CHARS,
    COMPACTION_MAX_OUTPUT_CHARS,
)
from app.services import tool_shape_service
from app.services.tool_shape_service import (
    compute_payload_metrics,
    record_observed_shape,
)
from tests.helpers import last_await, tool_call_request

pytestmark = pytest.mark.unit

WROTE = (
    "/mnt/jfs/users/u1/sessions/conv1/tool_outputs/raw.jsonl",
    "/workspace/sessions/conv1/tool_outputs/raw.jsonl",
)


def _github_pr_list(count: int, *, body_repeat: int = 120) -> str:
    prs = [
        {
            "number": i,
            "title": f"PR {i}: improve integration throughput",
            "state": "open",
            "draft": False,
            "html_url": f"https://github.com/org/repo/pull/{i}",
            "diff_url": f"https://github.com/org/repo/pull/{i}.diff",
            "patch_url": f"https://github.com/org/repo/pull/{i}.patch",
            "commits_url": f"https://api.github.com/repos/org/repo/pulls/{i}/commits",
            "comments_url": f"https://api.github.com/repos/org/repo/issues/{i}/comments",
            "node_id": f"PR_kwDOA{i:06d}",
            "etag": f"W/{i}",
            "closed_at": None,
            "merged_at": None,
            "merge_commit_sha": None,
            "empty_meta": {},
            "empty_tags": [],
            "author": {
                "id": 100 + i,
                "login": f"dev{i}",
                "avatar_url": f"https://avatars.githubusercontent.com/u/{i}",
                "gravatar_id": "",
                "url": f"https://api.github.com/users/dev{i}",
                "html_url": f"https://github.com/dev{i}",
                "type": "User",
                "site_admin": False,
            },
            "labels": [
                {"id": 1, "name": "perf", "color": "00ff00", "description": "Performance"},
                {"id": 2, "name": "backend", "color": "0000ff", "description": "API"},
            ],
            "body": f"Summary for PR {i}\n\n" + ("detailed benchmark analysis " * body_repeat),
        }
        for i in range(1, count + 1)
    ]
    return json.dumps(
        {"data": {"total_count": count, "pull_requests": prs}, "successful": True, "error": None}
    )


def _github_repo_list(count: int) -> str:
    repos = []
    for i in range(1, count + 1):
        repo: dict[str, object] = {
            "id": i,
            "name": f"service-{i}",
            "full_name": f"org/service-{i}",
            "private": False,
            "html_url": f"https://github.com/org/service-{i}",
            "description": f"Core microservice {i}",
            "node_id": f"R_kgDO{i:06d}",
            "owner": {
                "id": 1,
                "login": "org",
                "avatar_url": "https://avatars.githubusercontent.com/u/1",
                "url": "https://api.github.com/users/org",
                "html_url": "https://github.com/org",
                "type": "Organization",
            },
            "homepage": None,
            "topics": [],
        }
        for suffix in (
            "forks",
            "keys",
            "collaborators",
            "teams",
            "hooks",
            "issue_events",
            "events",
            "assignees",
            "branches",
            "tags",
            "blobs",
            "git_tags",
            "git_refs",
            "trees",
            "statuses",
            "languages",
            "stargazers",
            "contributors",
            "subscribers",
            "subscription",
            "commits",
            "git_commits",
            "comments",
            "issue_comment",
            "contents",
            "compare",
            "merges",
            "archive",
            "downloads",
            "issues",
            "pulls",
            "milestones",
            "notifications",
            "labels",
            "releases",
            "deployments",
        ):
            repo[f"{suffix}_url"] = f"https://api.github.com/repos/org/service-{i}/{suffix}/{{id}}"
        repos.append(repo)
    return json.dumps({"data": {"repositories": repos}, "successful": True})


class TestUniversalResponseSlimmer:
    def test_large_github_pr_list_slims_under_32kb_with_all_items_inline(self) -> None:
        raw = _github_pr_list(40, body_repeat=80)
        assert len(raw) > COMPACTION_MAX_OUTPUT_CHARS

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.record_count == 40
        assert slimmed.slimmed_chars <= COMPACTION_MAX_OUTPUT_CHARS
        assert slimmed.prose_excerpted is True
        parsed = json.loads(slimmed.rendered)
        prs = parsed["data"]["pull_requests"]
        assert len(prs) == 40
        first = prs[0]
        assert first["number"] == 1
        assert first["html_url"] == "https://github.com/org/repo/pull/1"
        assert first["author"] == "dev1"
        assert first["labels"] == ["perf", "backend"]
        assert "diff_url" not in first
        assert "node_id" not in first
        assert "closed_at" not in first
        assert "empty_meta" not in first
        assert "empty_tags" not in first
        assert len(first["body"]) <= MAX_PROSE_EXCERPT_CHARS
        assert first["body"].endswith("…")

    def test_huge_repo_list_slims_losslessly_without_prose_excerpting(self) -> None:
        raw = _github_repo_list(40)
        assert len(raw) > 100_000

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.prose_excerpted is False
        assert slimmed.slimmed_chars < COMPACTION_MAX_OUTPUT_CHARS
        parsed = json.loads(slimmed.rendered)
        repos = parsed["data"]["repositories"]
        assert len(repos) == 40
        assert repos[0]["owner"] == "org"
        assert repos[0]["html_url"] == "https://github.com/org/service-1"
        assert repos[0]["description"] == "Core microservice 1"
        assert "forks_url" not in repos[0]
        assert "node_id" not in repos[0]

    def test_small_lists_and_small_payloads_are_untouched(self) -> None:
        small_count = _github_pr_list(4, body_repeat=200)
        assert len(small_count) > 8_000
        assert slim_structured_payload(small_count) is None

        small_size = _github_pr_list(10, body_repeat=1)
        assert len(small_size) < 8_000 or slim_structured_payload(small_size) is not None
        tiny = json.dumps({"items": [{"id": i, "title": f"t{i}"} for i in range(10)]})
        assert slim_structured_payload(tiny) is None

    def test_jira_and_linear_envelopes_with_meta_sibling_slim_cleanly(self) -> None:
        issues = [
            {
                "id": f"ISS-{i}",
                "title": f"Issue {i}",
                "web_url": f"https://linear.app/team/issue/ISS-{i}",
                "selfLink": f"https://api.example.com/issues/{i}",
                "_links": {"self": f"/issues/{i}"},
                "creator": {
                    "accountId": f"acc-{i}",
                    "displayName": f"Alice {i}",
                    "avatarUrl": "https://cdn.example.com/a.png",
                    "active": True,
                },
                "assignees": [
                    {"id": "u1", "name": "Bob", "email": "bob@co.com", "avatar_url": "x"},
                ],
                "tags": [{"id": "t1", "name": "urgent", "color": "#f00"}],
                "description": "Long issue details " * 80,
                "resolved_at": None,
            }
            for i in range(1, 25)
        ]
        raw = json.dumps({"issues": issues, "meta": {"next_cursor": "abc123", "has_more": True}})
        assert len(raw) > COMPACTION_MAX_OUTPUT_CHARS

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.slimmed_chars <= COMPACTION_MAX_OUTPUT_CHARS
        parsed = json.loads(slimmed.rendered)
        assert parsed["meta"] == {"next_cursor": "abc123", "has_more": True}
        first = parsed["issues"][0]
        assert first["creator"] == "Alice 1"
        assert first["assignees"] == ["Bob"]
        assert first["tags"] == ["urgent"]
        assert first["web_url"] == "https://linear.app/team/issue/ISS-1"
        assert "selfLink" not in first
        assert "_links" not in first
        assert "resolved_at" not in first

    def test_locate_record_list_handles_arbitrary_keys_and_empty_error_siblings(self) -> None:
        payload = {
            "data": {"tickets": [{"id": 1}, {"id": 2}], "warnings": []},
            "meta": {"page": 1},
        }
        located = locate_record_list(payload, allow_empty=False)
        assert located is not None
        assert located.path == ("data", "tickets")
        assert len(located.records) == 2

    def test_slim_records_for_preview_packs_many_records_into_16kb(self) -> None:
        raw_records = json.loads(_github_pr_list(45, body_repeat=100))["data"]["pull_requests"]
        slimmed, excerpted = slim_records_for_preview(raw_records, budget=16_000)
        assert excerpted is True
        assert len(slimmed) == 45
        assert len(json.dumps(slimmed, ensure_ascii=False, separators=(",", ":"))) <= 16_000

    def test_small_count_payload_over_max_chars_still_slims_cleanly(self) -> None:
        """A 2-record payload exceeding max_chars (like GITHUB_CUSTOM_GATHER_CONTEXT) must slim inline."""
        raw = json.dumps(
            {
                "data": {
                    "assigned_issues": [
                        {
                            "id": i,
                            "number": 100 + i,
                            "title": f"Large issue {i}",
                            "state": "open",
                            "html_url": f"https://github.com/org/repo/issues/{100 + i}",
                            "events_url": f"https://api.github.com/issues/{i}/events",
                            "node_id": f"I_kwDO{i}",
                            "assignee": {
                                "id": 1,
                                "login": "founder",
                                "avatar_url": "https://avatars.example.com/1",
                                "followers_url": "https://api.github.com/u/1/followers",
                            },
                            "labels": [{"id": 1, "name": "priority", "color": "ff0000"}],
                            "body": f"Spec {i}: " + ("detailed requirements text " * 900),
                        }
                        for i in (1, 2)
                    ],
                    "assigned_prs": [],
                    "review_requests": [],
                },
                "successful": True,
                "error": None,
            }
        )
        assert len(raw) > COMPACTION_MAX_OUTPUT_CHARS

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.record_count == 2
        assert slimmed.slimmed_chars <= COMPACTION_MAX_OUTPUT_CHARS
        assert slimmed.prose_excerpted is True
        first = slimmed.records[0]
        assert first["assignee"] == "founder"
        assert first["labels"] == ["priority"]
        assert "events_url" not in first
        assert "node_id" not in first

    def test_hundred_record_graphql_list_with_long_descriptions_fits_under_32kb(self) -> None:
        """GraphQL nodes wrappers, state dicts, and 100 bulky descriptions slim under 32 KB."""
        issues = [
            {
                "id": f"00000000-0000-0000-0000-{i:012d}",
                "identifier": f"ENG-{i}",
                "title": f"Investigate slow build slice {i}",
                "state": {"name": "Backlog"},
                "priority": 0,
                "assignee": None,
                "labels": {"nodes": [{"id": f"lbl-{i}", "name": "ci-slower"}]},
                "description": f"Run {i} slowed down.\n\n" + ("benchmark detail line " * 55),
            }
            for i in range(1, 101)
        ]
        raw = json.dumps(
            {
                "data": {"issues": issues, "page_info": {"hasNextPage": True, "endCursor": "e1"}},
                "error": None,
                "successful": True,
            }
        )
        assert len(raw) > 130_000

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.record_count == 100
        assert slimmed.slimmed_chars <= COMPACTION_MAX_OUTPUT_CHARS
        assert slimmed.prose_excerpted is True
        first = slimmed.records[0]
        assert first["identifier"] == "ENG-1"
        assert first["state"] == "Backlog"
        assert first["labels"] == ["ci-slower"]

    def test_rich_text_typed_properties_and_shared_constants_collapse_universally(self) -> None:
        """Rich-text spans, typed property wrappers, covers, and repeated constants collapse."""
        pages = [
            {
                "id": f"page-{i:04d}",
                "object": "page",
                "archived": False,
                "in_trash": False,
                "created_by": {"id": "user-uuid-1", "object": "user"},
                "last_edited_by": {"id": "user-uuid-1", "object": "user"},
                "created_time": "2026-01-01T00:00:00.000Z",
                "url": f"https://example.com/p/doc-{i}",
                "cover": {
                    "type": "file",
                    "file": {"url": "https://s3.example.com/signed?" + ("sig=" * 120)},
                },
                "properties": {
                    "Title": {
                        "id": "title",
                        "type": "title",
                        "title": [
                            {
                                "type": "text",
                                "plain_text": f"Doc {i}",
                                "annotations": {"bold": False, "italic": False, "color": "default"},
                                "text": {"content": f"Doc {i}", "link": None},
                            }
                        ],
                    },
                    "Status": {
                        "id": "st1",
                        "type": "select",
                        "select": {"id": "o1", "name": "Active", "color": "green"},
                    },
                    "Links": {
                        "id": "rel1",
                        "type": "relation",
                        "has_more": False,
                        "relation": [{"id": "rel-a"}, {"id": "rel-b"}],
                    },
                },
            }
            for i in range(1, 81)
        ]
        raw = json.dumps({"data": {"results": pages, "page_or_database": {}}, "successful": True})
        assert len(raw) > 100_000

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.slimmed_chars <= COMPACTION_MAX_OUTPUT_CHARS
        first = slimmed.records[0]
        assert "cover" not in first
        assert first["properties"] == {
            "Title": "Doc 1",
            "Status": "Active",
            "Links": ["rel-a", "rel-b"],
        }
        assert first["url"] == "https://example.com/p/doc-1"

    def test_oversized_non_prose_string_field_is_trimmed_when_over_budget(self) -> None:
        """Long text under arbitrary field names (not just body/description) still trims cleanly."""
        items = [
            {
                "id": f"rec-{i}",
                "title": f"Record {i}",
                "raw_transcript": f"Transcript {i}: " + ("spoken words " * 200),
            }
            for i in range(1, 25)
        ]
        raw = json.dumps({"items": items})
        assert len(raw) > COMPACTION_MAX_OUTPUT_CHARS

        slimmed = slim_structured_payload(raw, max_chars=COMPACTION_MAX_OUTPUT_CHARS)

        assert slimmed is not None
        assert slimmed.slimmed_chars <= COMPACTION_MAX_OUTPUT_CHARS
        assert slimmed.prose_excerpted is True
        assert slimmed.records[0]["id"] == "rec-1"
        assert str(slimmed.records[0]["raw_transcript"]).endswith("…")


class TestCompactionUniversalSlimmingInvariant:
    async def test_raw_payload_spills_losslessly_before_returning_slimmed_inline(self) -> None:
        raw = _github_pr_list(35, body_repeat=80)
        assert len(raw) > COMPACTION_MAX_OUTPUT_CHARS

        with patch.object(
            compaction_mod, "write_session_file", new_callable=AsyncMock, return_value=WROTE
        ) as mock_write:
            msg = await compact_tool_output(
                ToolOutput(content=raw, tool_name="GITHUB_LIST_PULL_REQUESTS", tool_call_id="c1"),
                Workspace(user_id="u1", conversation_id="conv1"),
                CompactionPolicy(
                    max_output_chars=COMPACTION_MAX_OUTPUT_CHARS,
                    compaction_threshold=0.4,
                    llm_digest_min_chars=COMPACTION_LLM_DIGEST_MIN_CHARS,
                ),
                context_usage=0.1,
            )

        assert msg is not None
        mock_write.assert_awaited_once()
        written_lines = last_await(mock_write).kwargs["content"].splitlines()
        assert len(written_lines) == 35
        # Spilled raw record retains full untouched body and raw nested author dict.
        raw_first = json.loads(written_lines[0])
        assert len(raw_first["body"]) > 1_000
        assert isinstance(raw_first["author"], dict)
        assert msg.additional_kwargs["compaction_strategy"] == "slimmed_inline_workspace_spill"
        assert read_offload(msg) is not None
        assert "all 35 records inline" in msg.content
        assert WROTE[1] in msg.content

    async def test_huge_list_still_over_32kb_uses_slimmed_preview_and_spills_raw(self) -> None:
        raw = _github_pr_list(250, body_repeat=80)
        assert len(raw) > 500_000
        mw = WorkspaceCompactionMiddleware(
            max_output_chars=COMPACTION_MAX_OUTPUT_CHARS,
            llm_digest_min_chars=COMPACTION_LLM_DIGEST_MIN_CHARS,
        )
        req = tool_call_request(
            {"name": "GITHUB_LIST_PULL_REQUESTS", "id": "c1", "args": {}},
            configurable={"user_id": "u1", "vfs_session_id": "conv1"},
            state={"messages": []},
        )

        async def handler(_req: object) -> ToolMessage:
            return ToolMessage(content=raw, tool_call_id="c1", name="GITHUB_LIST_PULL_REQUESTS")

        with patch.object(
            compaction_mod, "write_session_file", new_callable=AsyncMock, return_value=WROTE
        ) as mock_write:
            res = await mw.awrap_tool_call(req, handler)

        mock_write.assert_awaited_once()
        assert isinstance(res, Command)
        msg = res.update["messages"][0]
        assert msg.additional_kwargs["compaction_strategy"] == "inline_preview_workspace_spill"
        assert "(prose excerpted):" in msg.content
        # Many slimmed records fit in the 16 KB preview instead of only 2 raw PRs.
        shown = int(msg.content.split("Showing ")[1].split(" of 250")[0])
        assert shown >= 25


class TestToolBloatRadar:
    def test_compute_payload_metrics_identifies_top_three_heavy_fields_without_pii(self) -> None:
        records = [
            {
                "id": f"r{i}",
                "body": "x" * 900,
                "diff_url": "https://example.com/" + ("y" * 200),
                "title": f"Item {i}",
                "Sarah Chen - private note": "z" * 1500,
            }
            for i in range(15)
        ]
        metrics = compute_payload_metrics({"data": {"items": records}})

        assert metrics.chars > 8_000
        assert metrics.record_count == 15
        field_names = [entry["field"] for entry in metrics.heavy_fields]
        assert field_names[0] == "body"
        assert "diff_url" in field_names
        assert "Sarah Chen - private note" not in field_names
        assert len(field_names) <= 3

    async def test_record_observed_shape_logs_bloat_radar(self) -> None:
        repo = MagicMock()
        repo.get_shape = AsyncMock(return_value=None)
        repo.record = AsyncMock()
        payload = {"items": [{"id": i, "body": "a" * 1_000} for i in range(12)]}

        with (
            patch("app.services.tool_shape_service.tool_shapes_repository", repo),
            patch.object(tool_shape_service, "log") as mock_log,
        ):
            await record_observed_shape("GITHUB_LIST_ISSUES", payload, integration_id=None)

        mock_log.set_ns.assert_called_once()
        ns_args, ns_kwargs = mock_log.set_ns.call_args
        assert ns_args == ("tool_bloat",)
        assert ns_kwargs["tool"] == "GITHUB_LIST_ISSUES"
        assert ns_kwargs["record_count"] == 12
        assert ns_kwargs["chars"] > 8_000
        mock_log.info.assert_called_once()
        info_kwargs = mock_log.info.call_args.kwargs
        assert info_kwargs["tool_name"] == "GITHUB_LIST_ISSUES"
        assert info_kwargs["record_count"] == 12
        assert info_kwargs["heavy_fields"][0]["field"] == "body"
