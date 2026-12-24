"""Tests for profile extractor (LLM-based username extraction from emails)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.memory.profile_extractor import (
    PLATFORM_CONFIG,
    ProfileEmail,
    UsernameExtraction,
    _deduplicate_emails,
    _filter_garbage_content,
    build_profile_url,
    extract_username_with_llm,
    validate_username,
)
from tests.helpers import last_await

# ---------------------------------------------------------------------------
# validate_username
# ---------------------------------------------------------------------------


class TestValidateUsername:
    def test_valid_github_username(self) -> None:
        assert validate_username("octocat", "github") is True

    def test_valid_twitter_username(self) -> None:
        assert validate_username("jack", "twitter") is True

    def test_invalid_twitter_username_too_long(self) -> None:
        assert validate_username("a" * 20, "twitter") is False

    def test_empty_username(self) -> None:
        assert validate_username("", "github") is False

    def test_not_found_username(self) -> None:
        assert validate_username("NOT_FOUND", "github") is False

    def test_unknown_platform(self) -> None:
        assert validate_username("user", "unknown_platform") is False

    def test_valid_linkedin_username(self) -> None:
        assert validate_username("john-doe", "linkedin") is True

    def test_valid_instagram_username(self) -> None:
        assert validate_username("john.doe", "instagram") is True

    def test_invalid_github_start_with_hyphen(self) -> None:
        assert validate_username("-invalid", "github") is False

    def test_valid_reddit_username(self) -> None:
        assert validate_username("cool_user", "reddit") is True

    def test_valid_medium_username(self) -> None:
        assert validate_username("my-blog", "medium") is True

    def test_strips_whitespace(self) -> None:
        assert validate_username(" jack ", "twitter") is True

    @pytest.mark.parametrize(
        "platform",
        list(PLATFORM_CONFIG.keys()),
    )
    def test_all_platforms_have_regex(self, platform: str) -> None:
        # Ensures every platform config has a working regex
        assert "regex_pattern" in PLATFORM_CONFIG[platform]


# ---------------------------------------------------------------------------
# build_profile_url
# ---------------------------------------------------------------------------


class TestBuildProfileUrl:
    def test_github_url(self) -> None:
        assert build_profile_url("octocat", "github") == "https://github.com/octocat"

    def test_twitter_url(self) -> None:
        assert build_profile_url("jack", "twitter") == "https://x.com/jack"

    def test_substack_url(self) -> None:
        assert build_profile_url("myblog", "substack") == "https://myblog.substack.com"

    def test_unknown_platform_returns_empty(self) -> None:
        assert build_profile_url("user", "unknown_platform") == ""

    def test_medium_url_with_at(self) -> None:
        assert build_profile_url("user123", "medium") == "https://medium.com/@user123"

    @pytest.mark.parametrize("platform", list(PLATFORM_CONFIG.keys()))
    def test_all_platforms_build_url(self, platform: str) -> None:
        url = build_profile_url("testuser", platform)
        assert url != ""
        assert "testuser" in url


# ---------------------------------------------------------------------------
# _filter_garbage_content
# ---------------------------------------------------------------------------


class TestFilterGarbageContent:
    def test_removes_html_tags(self) -> None:
        result = _filter_garbage_content("<p>Hello <b>World</b></p>")
        assert "<p>" not in result
        assert "Hello" in result
        assert "World" in result

    def test_removes_repetitive_chars(self) -> None:
        result = _filter_garbage_content("text ========== more text")
        assert "==========" not in result

    def test_removes_code_block_markers(self) -> None:
        result = _filter_garbage_content("```python\ncode\n```")
        assert "```" not in result

    def test_removes_long_urls(self) -> None:
        long_url = "https://example.com/" + "a" * 60
        result = _filter_garbage_content(f"Check {long_url} out")
        assert long_url not in result

    def test_preserves_short_text(self) -> None:
        text = "Hello, @username! Welcome back."
        result = _filter_garbage_content(text)
        assert "@username" in result

    def test_removes_dashes(self) -> None:
        result = _filter_garbage_content("text ------- more text")
        assert "-------" not in result


# ---------------------------------------------------------------------------
# _deduplicate_emails
# ---------------------------------------------------------------------------


class TestDeduplicateEmails:
    def test_empty_list(self) -> None:
        assert _deduplicate_emails([]) == []

    def test_no_duplicates(self) -> None:
        emails = [
            ProfileEmail(messageText="Hello from GitHub about your PR"),
            ProfileEmail(messageText="LinkedIn notification about a new connection"),
        ]
        result = _deduplicate_emails(emails)
        assert len(result) == 2

    def test_removes_exact_duplicates(self) -> None:
        emails = [
            ProfileEmail(messageText="Hello from GitHub about your PR merge"),
            ProfileEmail(messageText="Hello from GitHub about your PR merge"),
        ]
        result = _deduplicate_emails(emails)
        assert len(result) == 1

    def test_removes_near_duplicates(self) -> None:
        # Very similar content (same template, different IDs)
        emails = [
            ProfileEmail(messageText="Your pull request was merged by user in repo"),
            ProfileEmail(messageText="Your pull request was merged by user in repo"),
        ]
        result = _deduplicate_emails(emails)
        assert len(result) == 1

    def test_one_notice_sent_to_two_addresses_counts_once(self) -> None:
        notice = "Your invoice is ready for"
        emails = [
            ProfileEmail(messageText=f"{notice} {'q' * 40}@mail.example.com"),
            ProfileEmail(messageText=f"{notice} {'z' * 40}@other.example.org"),
        ]
        assert _deduplicate_emails(emails) == emails[:1]

    def test_an_email_holding_only_an_address_is_left_out(self) -> None:
        emails = [
            ProfileEmail(messageText="ana@mail.example.com"),
            ProfileEmail(messageText="Valid content here from a platform notification"),
        ]
        assert _deduplicate_emails(emails) == emails[1:]

    def test_keeps_different_emails(self) -> None:
        emails = [
            ProfileEmail(
                messageText="Welcome to GitHub! Your account is ready. Start coding today."
            ),
            ProfileEmail(
                messageText="New security alert for your repository. Please review immediately."
            ),
        ]
        result = _deduplicate_emails(emails)
        assert len(result) == 2

    def test_skips_empty_content(self) -> None:
        emails = [
            ProfileEmail(messageText=""),
            ProfileEmail(messageText="Valid content here from a platform notification"),
        ]
        result = _deduplicate_emails(emails)
        assert len(result) == 1

    def test_returns_original_if_all_empty(self) -> None:
        emails = [ProfileEmail(messageText=""), ProfileEmail(messageText="")]
        result = _deduplicate_emails(emails)
        # Falls back to original emails
        assert result == emails


# ---------------------------------------------------------------------------
# UsernameExtraction model
# ---------------------------------------------------------------------------


class TestUsernameExtraction:
    def test_basic_model(self) -> None:
        extraction = UsernameExtraction(username="octocat", confidence="high")
        assert extraction.username == "octocat"
        assert extraction.confidence == "high"


# ---------------------------------------------------------------------------
# extract_username_with_llm
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestExtractUsernameWithLLM:
    async def test_empty_emails_returns_not_found(self) -> None:
        result = await extract_username_with_llm("github", [], user_id="u1")
        assert result == "NOT_FOUND"

    async def test_unknown_platform_returns_not_found(self) -> None:
        result = await extract_username_with_llm(
            "unknown_platform", [{"messageText": "hi"}], user_id="u1"
        )
        assert result == "NOT_FOUND"

    @patch("app.agents.memory.profile_extractor.settings")
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_successful_extraction(
        self, mock_ainvoke_structured: AsyncMock, mock_settings: MagicMock
    ) -> None:
        mock_settings.DEBUG_EMAIL_PROCESSING = False
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="octocat", confidence="high"
        )

        emails: list[dict[str, object]] = [
            {
                "messageText": "Welcome back, @octocat! Your PR was merged.",
                "subject": "PR merged",
            },
        ]

        result = await extract_username_with_llm("github", emails, user_id="u1")
        assert result == "octocat"

    @patch("app.agents.memory.profile_extractor.settings")
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_cleans_at_symbol(
        self, mock_ainvoke_structured: AsyncMock, mock_settings: MagicMock
    ) -> None:
        mock_settings.DEBUG_EMAIL_PROCESSING = False
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="@octocat", confidence="high"
        )

        emails: list[dict[str, object]] = [
            {"messageText": "Hello @octocat from GitHub", "subject": "Test"}
        ]

        result = await extract_username_with_llm("github", emails, user_id="u1")
        assert result == "octocat"

    @patch("app.agents.memory.profile_extractor.settings")
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_llm_error_returns_not_found(
        self, mock_ainvoke_structured: AsyncMock, mock_settings: MagicMock
    ) -> None:
        mock_settings.DEBUG_EMAIL_PROCESSING = False
        mock_ainvoke_structured.side_effect = RuntimeError("LLM error")

        emails: list[dict[str, object]] = [
            {"messageText": "Hello from GitHub notifications", "subject": "Test"}
        ]

        result = await extract_username_with_llm("github", emails, user_id="u1")
        assert result == "NOT_FOUND"

    @patch("app.agents.memory.profile_extractor.settings")
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_with_user_name_context(
        self, mock_ainvoke_structured: AsyncMock, mock_settings: MagicMock
    ) -> None:
        mock_settings.DEBUG_EMAIL_PROCESSING = False
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="jdoe", confidence="high"
        )

        emails: list[dict[str, object]] = [
            {"messageText": "Welcome @jdoe to GitHub", "subject": "Test"}
        ]

        result = await extract_username_with_llm(
            "github", emails, user_name="John Doe", user_id="u1"
        )
        assert result == "jdoe"

    @patch("app.agents.memory.profile_extractor.settings")
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_short_content_skipped(
        self, mock_ainvoke_structured: AsyncMock, mock_settings: MagicMock
    ) -> None:
        """Emails with very short cleaned content are skipped."""
        mock_settings.DEBUG_EMAIL_PROCESSING = False
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="NOT_FOUND", confidence="low"
        )

        # Email with very short content after cleaning
        emails: list[dict[str, object]] = [{"messageText": "hi", "subject": "Test"}]

        result = await extract_username_with_llm("github", emails, user_id="u1")
        assert result == "NOT_FOUND"

    @patch("app.agents.memory.profile_extractor._write_debug_json", new_callable=AsyncMock)
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_prompt_shows_each_email_subject_and_a_placeholder_when_missing(
        self, mock_ainvoke_structured: AsyncMock, _mock_debug: AsyncMock
    ) -> None:
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="octocat", confidence="high"
        )
        emails: list[dict[str, object]] = [
            {"messageText": "Welcome back, @octocat! Your PR was merged.", "subject": "PR merged"},
            {"messageText": "Security alert for your repository, please review soon."},
        ]

        await extract_username_with_llm("github", emails, user_id="u1")

        prompt = last_await(mock_ainvoke_structured).args[1]
        assert "Subject: PR merged\n" in prompt
        assert "Subject: [No Subject]\n" in prompt

    @patch("app.agents.memory.profile_extractor._write_debug_json", new_callable=AsyncMock)
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_repeated_emails_reach_the_prompt_once(
        self, mock_ainvoke_structured: AsyncMock, _mock_debug: AsyncMock
    ) -> None:
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="octocat", confidence="high"
        )
        repeated: dict[str, object] = {
            "messageText": "Your pull request was merged by octocat in the repo",
            "subject": "PR merged",
        }

        await extract_username_with_llm("github", [repeated, dict(repeated)], user_id="u1")

        prompt = last_await(mock_ainvoke_structured).args[1]
        assert prompt.count("Subject: PR merged") == 1

    @patch("app.agents.memory.profile_extractor._write_debug_json", new_callable=AsyncMock)
    @patch("app.agents.memory.profile_extractor.ainvoke_structured", new_callable=AsyncMock)
    async def test_debug_dump_lists_the_deduplicated_emails(
        self, mock_ainvoke_structured: AsyncMock, mock_debug: AsyncMock
    ) -> None:
        mock_ainvoke_structured.return_value = UsernameExtraction(
            username="octocat", confidence="high"
        )
        email: dict[str, object] = {
            "messageText": "Your pull request was merged by octocat in the repo",
            "subject": "PR merged",
            "sender": "noreply@github.com",
        }

        await extract_username_with_llm("github", [email, dict(email)], user_id="u1")

        dedup_call = next(c for c in mock_debug.await_args_list if c.args[1] == "deduplication")
        assert dedup_call.args[2] == {
            "platform": "github",
            "original_count": 2,
            "deduplicated_count": 1,
            "removed_count": 1,
            "unique_emails": [{"subject": "PR merged", "sender": "noreply@github.com"}],
        }


# ---------------------------------------------------------------------------
# PLATFORM_CONFIG completeness
# ---------------------------------------------------------------------------


class TestPlatformConfig:
    @pytest.mark.parametrize("platform", list(PLATFORM_CONFIG.keys()))
    def test_all_platforms_have_required_keys(self, platform: str) -> None:
        config = PLATFORM_CONFIG[platform]
        assert "sender_domains" in config
        assert "url_template" in config
        assert "regex_pattern" in config
        assert len(config["sender_domains"]) > 0

    def test_expected_platforms_present(self) -> None:
        expected = {"twitter", "github", "linkedin", "reddit", "instagram"}
        assert expected.issubset(set(PLATFORM_CONFIG.keys()))
