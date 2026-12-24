"""Outlook attachment hook: workspace-local paths become grant URLs.

OUTLOOK_SEND_EMAIL / OUTLOOK_CREATE_DRAFT take attachment as a path string
Composio fetches itself. URL values and missing keys pass through untouched;
every workspace-local path triggers a mint — whether it arrives bare or inside
a list, since both reach Composio the same way (fail-closed abort when the user
is missing or the mint fails). The user_id strip keeps model-supplied
identity out of hook params (mirrors gmail).
"""

from unittest.mock import MagicMock, patch

from composio.types import Tool, ToolExecuteParams
from pydantic import ValidationError
import pytest

from app.services.composio.hooks.outlook_hooks import (
    _needs_grant,
    outlook_attachment_before_hook,
    outlook_hide_user_id_schema_modifier,
)
from app.services.composio.hooks.registry import HookAbortError
from tests.helpers import at, unchecked

HOOKS = "app.services.composio.hooks.outlook_hooks"


class TestOutlookHideUserIdSchemaModifier:
    def test_strips_user_id_from_props_and_required(self):
        schema = MagicMock(
            spec=Tool,
            input_parameters={
                "properties": {
                    "user_id": {"type": "string"},
                    "attachment": {"type": "string"},
                },
                "required": ["user_id"],
            },
        )
        out = outlook_hide_user_id_schema_modifier("OUTLOOK_SEND_EMAIL", "outlook", schema)
        assert "user_id" not in at(out.input_parameters, "properties")
        assert out.input_parameters["required"] == []
        assert "attachment" in at(out.input_parameters, "properties")

    def test_safe_without_user_id(self):
        schema = MagicMock(
            spec=Tool, input_parameters={"properties": {"attachment": {"type": "string"}}}
        )
        out = outlook_hide_user_id_schema_modifier("OUTLOOK_SEND_EMAIL", "outlook", schema)
        assert out.input_parameters["properties"] == {"attachment": {"type": "string"}}


class TestOutlookAttachmentBeforeHook:
    def test_missing_attachment_key_is_noop(self):
        params: ToolExecuteParams = {"arguments": {"subject": "hi"}, "user_id": "u1"}
        assert outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params) is params

    def test_url_value_passes_through(self):
        arguments = {"attachment": "https://drive/download/1"}
        params: ToolExecuteParams = {"arguments": arguments, "user_id": "u1"}
        with patch(f"{HOOKS}.mint_share_url") as mint:
            out = outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
        assert mint.called is False
        assert out["arguments"] is arguments

    def test_plain_http_url_is_rejected(self):
        # An http:// attachment would be fetched by Composio's staging flow over
        # cleartext (CWE-319), so reject it rather than forward it. https:// and
        # workspace paths remain fine.
        arguments = {"attachment": "http://drive/download/1"}
        params: ToolExecuteParams = {"arguments": arguments, "user_id": "u1"}
        with (
            patch(f"{HOOKS}.mint_share_url") as mint,
            pytest.raises(HookAbortError, match="cleartext"),
        ):
            outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
        assert mint.called is False

    def test_needs_grant_distinguishes_paths_from_urls(self):
        # Only a non-URL path needs minting; either scheme (and non-strings) do not.
        assert _needs_grant("/workspace/a.pdf") is True
        assert _needs_grant("https://x/a.pdf") is False
        assert _needs_grant("http://x/a.pdf") is False
        assert _needs_grant(123) is False

    def test_url_list_passes_through(self):
        arguments = {"attachment": ["https://x/a.pdf"]}
        params: ToolExecuteParams = {"arguments": arguments, "user_id": "u1"}
        with patch(f"{HOOKS}.mint_share_url") as mint:
            outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
        assert mint.called is False

    def test_workspace_path_inside_a_list_is_minted(self):
        # "Accepts a single file or a list of files" — a list is a shape the
        # model will pick, and a raw /workspace path in it is just as unfetchable
        # by Composio as a bare one.
        params: ToolExecuteParams = {
            "arguments": {"attachment": ["/workspace/sessions/c/deck.pdf"]},
            "user_id": "u1",
        }
        with patch(f"{HOOKS}.mint_share_url", return_value="https://api/s?token=t") as mint:
            out = outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
        assert mint.call_args.kwargs["workspace_path"] == "/workspace/sessions/c/deck.pdf"
        assert out["arguments"]["attachment"] == ["https://api/s?token=t"]

    def test_mixed_list_mints_only_the_workspace_paths(self):
        params: ToolExecuteParams = {
            "arguments": {"attachment": ["https://x/a.pdf", "/workspace/b.pdf"]},
            "user_id": "u1",
        }
        with patch(f"{HOOKS}.mint_share_url", return_value="https://api/s?token=t") as mint:
            out = outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
        assert mint.call_count == 1
        assert out["arguments"]["attachment"] == ["https://x/a.pdf", "https://api/s?token=t"]

    def test_workspace_path_in_a_list_without_user_aborts(self):
        params: ToolExecuteParams = {"arguments": {"attachment": ["/workspace/a.pdf"]}}
        with pytest.raises(HookAbortError, match="user context"):
            outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)

    def test_non_dict_arguments_are_rejected_at_the_boundary(self):
        # Not a tool call at all: it fails to parse (the registry logs and runs
        # the tool with its params untouched) and nothing is minted.
        params = unchecked({"arguments": ["not-a-dict"], "user_id": "u1"})
        with patch(f"{HOOKS}.mint_share_url") as mint, pytest.raises(ValidationError):
            outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
        assert mint.called is False

    def test_workspace_path_mints_with_tool_attribution(self):
        params: ToolExecuteParams = {
            "arguments": {"attachment": "/workspace/sessions/c/deck.pdf"},
            "user_id": "u1",
        }
        with patch(
            f"{HOOKS}.mint_share_url", return_value="https://api/files/s/tok/deck.pdf"
        ) as mint:
            out = outlook_attachment_before_hook("OUTLOOK_CREATE_DRAFT", "outlook", params)
        assert mint.call_args.kwargs == {
            "user_id": "u1",
            "workspace_path": "/workspace/sessions/c/deck.pdf",
            "tool": "OUTLOOK_CREATE_DRAFT",
            "toolkit": "outlook",
        }
        assert out["arguments"]["attachment"] == "https://api/files/s/tok/deck.pdf"

    def test_missing_user_id_aborts(self):
        params: ToolExecuteParams = {"arguments": {"attachment": "/workspace/a.pdf"}}
        with pytest.raises(HookAbortError, match="user context"):
            outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)

    def test_mint_failure_aborts_loud(self):
        params: ToolExecuteParams = {
            "arguments": {"attachment": "/workspace/missing.pdf"},
            "user_id": "u1",
        }
        with patch(f"{HOOKS}.mint_share_url", side_effect=FileNotFoundError("gone")):
            with pytest.raises(HookAbortError, match="missing.pdf"):
                outlook_attachment_before_hook("OUTLOOK_SEND_EMAIL", "outlook", params)
