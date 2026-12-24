"""LLM-based profile username extraction from platform emails using structured output.

Flow:
1. Filter emails sent FROM trusted platforms (GitHub, LinkedIn, Twitter, etc.)
2. For each platform, send last 10 emails to LLM with extraction prompt
3. LLM returns username + confidence score using structured output
4. Validate username against platform-specific regex patterns
5. Build canonical profile URLs (e.g., https://x.com/username)
6. Return validated profile URLs ready for crawling
"""

import asyncio
from collections.abc import Mapping
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import time
from typing import TypedDict

from bs4 import BeautifulSoup  # For HTML cleaning
import ftfy
from pydantic import BaseModel, ConfigDict, Field

from app.agents.llm.client import ainvoke_structured, metered_config
from app.config.settings import settings
from app.constants.general import (
    DEDUPLICATION_SIMILARITY_THRESHOLD,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log


class PlatformConfig(TypedDict):
    """How one platform is recognised in email and turned into a profile URL.

    A TypedDict rather than a model: this is a hardcoded in-process table, so it
    crosses no validation boundary. Naming it is what lets url_template and
    regex_pattern read back as str — inferred, the table's value type
    collapses to str | list[str] and every read of it needs a cast.
    """

    #: Sender domains whose mail identifies this platform (e.g. "notify.twitter.com").
    sender_domains: list[str]
    #: Profile URL with a single ``{username}`` placeholder.
    url_template: str
    #: Anchored pattern a candidate username must match to be accepted.
    regex_pattern: str


PLATFORM_CONFIG: dict[str, PlatformConfig] = {
    "twitter": {
        "sender_domains": [
            "twitter.com",
            "x.com",
            "info.twitter.com",
            "notify.twitter.com",
        ],
        "url_template": "https://x.com/{username}",
        "regex_pattern": r"^[a-zA-Z0-9_]{1,15}$",
    },
    "github": {
        "sender_domains": ["github.com", "notifications.github.com"],
        "url_template": "https://github.com/{username}",
        "regex_pattern": r"^[a-zA-Z0-9](?:[a-zA-Z0-9]|-(?=[a-zA-Z0-9])){0,38}$",
    },
    "linkedin": {
        "sender_domains": [
            "linkedin.com",
            "e.linkedin.com",
            "messages-noreply.linkedin.com",
        ],
        "url_template": "https://linkedin.com/in/{username}",
        "regex_pattern": r"^[\w-]{3,100}$",
    },
    "reddit": {
        "sender_domains": ["reddit.com", "noreply.reddit.com"],
        "url_template": "https://reddit.com/user/{username}",
        "regex_pattern": r"^[a-zA-Z0-9_-]{3,20}$",
    },
    "medium": {
        "sender_domains": ["medium.com", "mg.medium.com"],
        "url_template": "https://medium.com/@{username}",
        "regex_pattern": r"^[a-zA-Z0-9_-]{3,50}$",
    },
    "instagram": {
        "sender_domains": ["instagram.com", "ig.me", "mail.instagram.com"],
        "url_template": "https://instagram.com/{username}",
        "regex_pattern": r"^[a-zA-Z0-9._]{1,30}$",
    },
    "tiktok": {
        "sender_domains": ["tiktok.com"],
        "url_template": "https://tiktok.com/@{username}",
        "regex_pattern": r"^[a-zA-Z0-9._]{2,24}$",
    },
    "youtube": {
        "sender_domains": ["youtube.com", "youtubecreators.com"],
        "url_template": "https://youtube.com/@{username}",
        "regex_pattern": r"^[a-zA-Z0-9_.-]{3,30}$",
    },
    "dribbble": {
        "sender_domains": ["dribbble.com"],
        "url_template": "https://dribbble.com/{username}",
        "regex_pattern": r"^[a-zA-Z0-9_-]{1,30}$",
    },
    "behance": {
        "sender_domains": ["behance.net", "mail.behance.net"],
        "url_template": "https://behance.net/{username}",
        "regex_pattern": r"^[a-zA-Z0-9_-]{1,30}$",
    },
    "devto": {
        "sender_domains": ["dev.to", "forem.com"],
        "url_template": "https://dev.to/{username}",
        "regex_pattern": r"^[a-zA-Z0-9_]{1,30}$",
    },
    "hashnode": {
        "sender_domains": ["hashnode.com"],
        "url_template": "https://hashnode.com/@{username}",
        "regex_pattern": r"^[a-zA-Z0-9_-]{1,39}$",
    },
    "substack": {
        "sender_domains": ["substack.com"],
        "url_template": "https://{username}.substack.com",
        "regex_pattern": r"^[a-zA-Z0-9-]{1,63}$",
    },
    "twitch": {
        "sender_domains": ["twitch.tv"],
        "url_template": "https://twitch.tv/{username}",
        "regex_pattern": r"^[a-zA-Z0-9_]{4,25}$",
    },
    "facebook": {
        "sender_domains": ["facebookmail.com", "fb.com"],
        "url_template": "https://facebook.com/{username}",
        "regex_pattern": r"^[a-zA-Z0-9.]{5,50}$",
    },
    "quora": {
        "sender_domains": ["quora.com"],
        "url_template": "https://quora.com/profile/{username}",
        "regex_pattern": r"^[\w-]{1,50}$",
    },
}


class UsernameExtraction(BaseModel):
    """Structured output for username extraction."""

    username: str = Field(
        description="The extracted username/handle without @ or / symbols. Return 'NOT_FOUND' if not found."
    )
    confidence: str = Field(
        description="Confidence level: 'high' if explicitly stated, 'medium' if inferred from context, 'low' if uncertain"
    )


EXTRACTION_PROMPT = """You are extracting the EMAIL RECIPIENT'S username/handle on {platform} from notification emails they RECEIVED.

USER CONTEXT:
{user_context}

CRITICAL RULE: The username MUST be written EXACTLY in the email. DO NOT create, construct, guess, or infer usernames.

CONTEXT: These emails were SENT TO the user. You need to find the RECIPIENT's username that is explicitly written in the email text.

ABSOLUTELY FORBIDDEN:
- DO NOT convert the user's name into a username (e.g., "John Doe" → "john-doe" is WRONG)
- DO NOT extract full names as usernames (e.g., "Sam Carter" is a NAME, not a username)
- DO NOT create usernames from email addresses (e.g., "john@example.com" → "john" is WRONG unless explicitly shown)
- DO NOT guess usernames based on context
- DO NOT extract newsletter author names (they're senders, not the recipient)
- DO NOT extract sender usernames or handles
- DO NOT make up ANY username that isn't explicitly written

PLATFORM-SPECIFIC GUIDANCE:
- YouTube: Look for handles like "@username" or "youtube.com/@username" (NOT full names like "John Doe")
- Discord: Look for usernames like "username" or "@username" (modern Discord usernames are alphanumeric, 2-32 chars)
- GitHub: Look for @mentions in PR descriptions, commit messages, or URLs like "github.com/username" (NOT "github.com/org/repo")
- Twitter/X: Look for @handles (e.g., "@jack", not "Jack Dorsey")
- LinkedIn: Look for profile URLs like "linkedin.com/in/username"

FOR GITHUB SPECIFICALLY:
- @mentions in PR bodies like "by @username" or "@username made their first contribution"
- Author in commit messages: "@username pushed"
- URLs like "github.com/username" (single path segment after domain)
- IGNORE: Organization/repo paths like "github.com/org/repo" or "github.com/org/repo/pull/123"

ONLY extract if you see EXACT TEXT like:
- "Your username: @username" or "Welcome back, @username"
- "You are signed in as @username"
- "Your {platform} handle is @username"
- A URL that says "your profile" or "view your profile": {platform}.com/@username
- Email footer: "You're receiving this because you're @username"
- Account settings showing: "Username: username"
- Channel/profile links: "youtube.com/@channelname"

The username must be LITERALLY WRITTEN in the email. If you have to guess, infer, or construct it → return "NOT_FOUND"

EXTRACTION RULES:
1. The username MUST appear as text in the email (not just implied)
2. Copy it EXACTLY as shown (preserve case, hyphens, underscores, periods, numbers)
3. Remove only @ or / prefix symbols if present
4. If unsure in ANY way → return "NOT_FOUND"
5. If you only see a full name (with spaces), return "NOT_FOUND" unless it's in a URL or clearly marked as username

EXAMPLES OF VALID EXTRACTION:
Email: "Welcome back, @johndoe123!"
Extract: "johndoe123" ✓

Email: "Your channel: youtube.com/@john.doe"
Extract: "john.doe" ✓

Email: "You're signed in as @john_doe"
Extract: "john_doe" ✓

Email: "Your Discord username: sambuilds"
Extract: "sambuilds" ✓

Email: "* fix: pricing page issues by @Sam-Carter in https://github.com/..."
Extract: "Sam-Carter" ✓ (GitHub @mention in PR description)

Email: "@samcodes pushed 1 commit."
Extract: "samcodes" ✓ (GitHub @mention for commit author)

Email: "View it on GitHub: https://github.com/octocat"
Extract: "octocat" ✓ (profile URL with single path segment)

EXAMPLES OF INVALID EXTRACTION (return "NOT_FOUND"):
Email: "Hi John Doe, thanks for subscribing!"
Extract: "NOT_FOUND" (full name with space, not a username)

Email: "Sam Carter uploaded a video"
Extract: "NOT_FOUND" (this is a channel NAME displayed, not the @handle)

Email: "Newsletter from John's Blog"
Extract: "NOT_FOUND" (John is the sender, not recipient's username)

Email: "Your email is john@example.com"
Extract: "NOT_FOUND" (email address, not username)

Email: "https://github.com/facebook/react"
Extract: "NOT_FOUND" (this is org/repo path, not a user profile)

Email: "https://github.com/microsoft/vscode/pull/123"
Extract: "NOT_FOUND" (PR URL, not a profile)

Platform: {platform}

Here are recent emails RECEIVED by the user from {platform}:

{emails_text}

Extract the RECIPIENT's username/handle ONLY if explicitly written (not inferred):"""


class ProfileEmail(BaseModel):
    """The fields of a Gmail message the username extraction reads."""

    model_config = ConfigDict(populate_by_name=True)

    subject: str | None = None
    sender: str | None = None
    message_text: str = Field(default="", alias="messageText")


async def _write_debug_json(platform: str, kind: str, payload: Mapping[str, object]) -> None:
    """Dump a debug payload beside this module when DEBUG_EMAIL_PROCESSING is on.

    The write runs in a worker thread: this is called from the async extraction
    path, and a plain open() there blocks the event loop (ASYNC230). It was
    also the same eight lines written three times, once per debug artefact.
    """
    if not settings.DEBUG_EMAIL_PROCESSING:
        return

    def _write() -> None:
        debug_dir = Path(__file__).parent / "debug_logs"
        debug_dir.mkdir(parents=True, exist_ok=True)
        (debug_dir / f"{platform}_{kind}.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )

    await asyncio.to_thread(_write)


def validate_username(username: str, platform: str) -> bool:
    """Validate an extracted username against the platform's regex pattern."""
    if not username or username == "NOT_FOUND":
        return False

    if platform not in PLATFORM_CONFIG:
        return False

    config: PlatformConfig = PLATFORM_CONFIG[platform]
    return bool(re.match(config["regex_pattern"], username.strip()))


def build_profile_url(username: str, platform: str) -> str:
    """Build the full profile URL from a username and platform."""
    if platform not in PLATFORM_CONFIG:
        return ""

    config: PlatformConfig = PLATFORM_CONFIG[platform]
    return config["url_template"].format(username=username)


def _filter_garbage_content(text: str) -> str:
    """Clean email text.

    Fix encoding (ftfy), strip HTML (BeautifulSoup), and remove noise
    patterns (repeated chars, code markers, long URLs).
    """
    # Fix text encoding issues (mojibake, unicode errors, etc.)
    text = ftfy.fix_text(text)

    # Remove HTML tags using BeautifulSoup (much better than regex)
    soup = BeautifulSoup(text, "html.parser")
    text = soup.get_text(separator=" ")

    # Remove excessive repetitive special characters (e.g., -----, ====, *****)
    text = re.sub(r"([^a-zA-Z0-9@])\1{5,}", " ", text)

    # Remove markdown/code block markers
    text = re.sub(r"```[a-z]*", " ", text)
    text = re.sub(r"---+", " ", text)

    # Remove URLs (keep domain but remove query params and long paths)
    text = re.sub(r"https?://[^\s]{50,}", " ", text)

    return text


def _deduplicate_emails(emails: list[ProfileEmail]) -> list[ProfileEmail]:
    """Remove near-duplicate emails by comparing normalized body similarity.

    Run before sending to the LLM. No count limit, just dedup.
    """
    if not emails:
        return []

    def normalize_content(text: str) -> str:
        """Normalize email content for comparison."""
        # Remove numbers (IDs, dates, counts)
        text = re.sub(r"\d+", "", text)
        # Remove URLs
        text = re.sub(r"https?://\S+", "", text)
        # Remove email addresses
        text = re.sub(r"(?<!\S)@*[^\s@]+@\S+", "", text)
        # Remove extra whitespace and normalize
        text = re.sub(r"\s+", " ", text)
        # Remove punctuation
        text = re.sub(r"[^\w\s]", "", text)
        return text.strip().lower()

    def calculate_similarity(text1: str, text2: str) -> float:
        """Calculate similarity ratio between two texts using sequence matching.

        Returns a value between 0 (completely different) and 1 (identical).
        """
        if not text1 or not text2:
            return 0.0

        # Use SequenceMatcher for robust similarity comparison
        return SequenceMatcher(None, text1, text2).ratio()

    unique_emails: list[ProfileEmail] = []
    normalized_bodies: list[str] = []

    for email in emails:
        # Get full email body (not truncated)
        content = email.message_text.strip()

        if not content:
            continue

        # Normalize the entire body
        normalized = normalize_content(content)

        if not normalized:
            continue

        # Check similarity against all existing unique emails
        is_duplicate = False
        for existing_normalized in normalized_bodies:
            similarity = calculate_similarity(normalized, existing_normalized)

            # If similarity exceeds threshold, consider it a duplicate
            if similarity >= DEDUPLICATION_SIMILARITY_THRESHOLD:
                is_duplicate = True
                break

        if not is_duplicate:
            normalized_bodies.append(normalized)
            unique_emails.append(email)
            # NO LIMIT - just remove duplicates

    return unique_emails or emails


async def extract_username_with_llm(
    platform: str,
    emails: list[dict[str, object]],
    user_name: str | None = None,
    *,
    user_id: str,
) -> str:
    """Use an LLM with structured output to extract the user's username from platform emails.

    Returns the username or "NOT_FOUND".
    """
    start_time = time.time()

    if not emails or platform not in PLATFORM_CONFIG:
        return "NOT_FOUND"

    # Deduplicate similar emails to avoid sending redundant context
    unique_emails = _deduplicate_emails([ProfileEmail.model_validate(e) for e in emails])
    log.info(
        f"{LogTag.MEMORY} Deduplicated platform emails",
        platform=platform,
        email_count=len(emails),
        unique_count=len(unique_emails),
    )

    await _write_debug_json(
        platform,
        "deduplication",
        {
            "platform": platform,
            "original_count": len(emails),
            "deduplicated_count": len(unique_emails),
            "removed_count": len(emails) - len(unique_emails),
            "unique_emails": [{"subject": e.subject, "sender": e.sender} for e in unique_emails],
        },
    )

    # Build context from unique emails with better cleaning
    email_context = []
    for i, email in enumerate(unique_emails, 1):
        subject = email.subject if email.subject is not None else "[No Subject]"
        raw_content = email.message_text

        # Filter garbage content first
        cleaned_content = _filter_garbage_content(raw_content)

        # Clean content: remove excessive newlines, special chars, but keep @mentions
        content = cleaned_content.replace("\r\n", " ").replace("\n", " ")
        content = re.sub(r"\s+", " ", content)  # Collapse multiple spaces
        content = content.strip()

        # Skip if content is too short after cleaning (likely all garbage)
        if len(content) < 20:
            continue

        # Extract all @mentions for easier detection
        mentions = re.findall(r"@([a-zA-Z0-9_-]+)", raw_content)
        mentions_str = ", ".join(f"@{m}" for m in mentions) if mentions else "None"

        email_context.append(
            f"Email {i}:\nSubject: {subject}\nMentions: {mentions_str}\nContent: {content}\n"
        )

    emails_text = "\n---\n".join(email_context)

    user_context = "The recipient's name is unknown."
    if user_name:
        user_context = f"The recipient's name is {user_name}. Look for usernames/handles associated with this person."

    await _write_debug_json(
        platform,
        "llm_input",
        {
            "platform": platform,
            "num_emails_sent": len(unique_emails),
            "emails_text_length": len(emails_text),
            "emails_text": emails_text,
        },
    )

    try:
        prompt = EXTRACTION_PROMPT.format(
            platform=platform,
            user_context=user_context,
            emails_text=emails_text,
        )
        result = await ainvoke_structured(
            UsernameExtraction,
            prompt,
            label="profile_extraction",
            config=metered_config(user_id),
        )

        username = result.username.strip()
        confidence = result.confidence

        username = username.replace("@", "").replace("\\n", "").strip()

        elapsed = time.time() - start_time
        log.info(
            f"{LogTag.MEMORY} LLM extracted username",
            platform=platform,
            username=username,
            confidence=confidence,
            duration_s=round(elapsed, 2),
        )

        await _write_debug_json(
            platform,
            "llm_output",
            {
                "platform": platform,
                "username": username,
                "confidence": confidence,
                "elapsed_seconds": elapsed,
                "result": result.model_dump(),
            },
        )

        return username

    except Exception as e:
        elapsed = time.time() - start_time
        log.error(
            f"{LogTag.MEMORY} LLM username extraction failed",
            platform=platform,
            duration_s=round(elapsed, 2),
            error_type=type(e).__name__,
            error=str(e),
        )
        return "NOT_FOUND"
