"""Canonical fingerprints for approval dedup (exact bytes, never fuzzy)."""

from datetime import datetime

import pytest

from app.services.hil.fingerprint import approval_fingerprint


@pytest.mark.unit
class TestApprovalFingerprint:
    def test_same_call_same_fingerprint_despite_key_order(self) -> None:
        a = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x", "subject": "hi"})
        b = approval_fingerprint("GMAIL_SEND_EMAIL", {"subject": "hi", "to": "b@x"})
        assert a == b

    def test_arg_change_new_fingerprint(self) -> None:
        a = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"})
        b = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "c@x"})
        assert a != b

    def test_tool_change_new_fingerprint(self) -> None:
        a = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"})
        b = approval_fingerprint("GMAIL_DELETE_EMAIL", {"to": "b@x"})
        assert a != b

    def test_a_submit_asked_again_in_other_words_is_the_same_approval(self) -> None:
        bound = {"index": 7, "label": "Create account", "site": "forms.example.com"}
        stamped = {"kind": "submit", "terms": [], "session": "s1", "form": "f1"}
        first: dict[str, object] = {
            **bound,
            **stamped,
            "why": "Create the account for aryan@example.com",
        }
        reworded: dict[str, object] = {
            **bound,
            **stamped,
            "why": "Create it with the user's changed email",
        }
        assert approval_fingerprint("browser_submit", first) == approval_fingerprint(
            "browser_submit", reworded
        )

    def test_a_submit_on_changed_form_values_is_a_new_approval(self) -> None:
        call = {"index": 7, "label": "Create account", "site": "forms.example.com", "why": "x"}
        assert approval_fingerprint("browser_submit", {**call, "form": "f1"}) != (
            approval_fingerprint("browser_submit", {**call, "form": "f2"})
        )

    def test_none_args_equals_empty_args(self) -> None:
        assert approval_fingerprint("T", None) == approval_fingerprint("T", {})

    def test_fingerprint_is_stable_hex(self) -> None:
        fp = approval_fingerprint("T", {"a": [1, {"b": 2}]})
        assert len(fp) == 32
        int(fp, 16)

    def test_fingerprint_bytes_are_pinned_so_stored_rows_still_dedup(self) -> None:
        """Live ledger rows are matched by this value, so any drift orphans them."""
        assert approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"}) == (
            "9807ab5780a9a2795e7638b44eb0b945"
        )

    def test_non_json_args_fingerprint_by_their_string_form(self) -> None:
        fp = approval_fingerprint("T", {"at": datetime(2026, 1, 1)})
        assert fp == "d34efa5d905c69678f77567655015228"

    def test_each_named_account_is_its_own_call(self) -> None:
        primary = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"})
        work = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"}, "work@acme.com")
        personal = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"}, "me@gmail.com")
        assert len({primary, work, personal}) == 3

    def test_a_named_account_fingerprint_bytes_are_pinned(self) -> None:
        """Rows proposed on a named account are matched by this value too."""
        assert approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"}, "work@acme.com") == (
            "07371097c12999ecec6e9ff510fd1465"
        )

    def test_each_grant_is_its_own_call_and_its_bytes_are_pinned(self) -> None:
        """An outside app's asks are matched by this value: one app's approval never answers another's."""
        gaias = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"})
        claude = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"}, grant="grant-claude")
        cursor = approval_fingerprint("GMAIL_SEND_EMAIL", {"to": "b@x"}, grant="grant-cursor")
        assert len({gaias, claude, cursor}) == 3
        assert claude == "3d4f0ceee113938e380b53fce2882067"

    def test_draft_hash_splits_draft_content_without_moving_ordinary_calls(self) -> None:
        base = approval_fingerprint("GMAIL_SEND_DRAFT", {"draft_id": "d-1"})
        assert base == approval_fingerprint(
            "GMAIL_SEND_DRAFT", {"draft_id": "d-1"}, draft_hash=None
        )
        first = approval_fingerprint("GMAIL_SEND_DRAFT", {"draft_id": "d-1"}, draft_hash="abc")
        second = approval_fingerprint("GMAIL_SEND_DRAFT", {"draft_id": "d-1"}, draft_hash="def")
        assert len({base, first, second}) == 3
        # Pin the `"draft"` key bytes against silent key drift.
        assert first != approval_fingerprint(
            "GMAIL_SEND_DRAFT", {"draft_id": "d-1", "DRAFT": "abc"}
        )
        assert first == approval_fingerprint(
            "GMAIL_SEND_DRAFT", {"draft_id": "d-1"}, draft_hash="abc"
        )
        from app.services.hil.fingerprint import canonical_digest

        assert first == canonical_digest(
            {"tool": "GMAIL_SEND_DRAFT", "args": {"draft_id": "d-1"}, "draft": "abc"}
        )
