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
