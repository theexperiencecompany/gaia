"""Drive one scripted request sequence against a baseline API and this checkout's, and diff the answers.

The baseline (default origin/master, the Mongo-era code) is checked out under /tmp; both stacks
boot through scripts/dev/sim-stack.sh with the dev auth bypass and the scripted LLM, on local
containers only. Each run mints a fresh user on both. Ids become <capture name> or <id>, run-time
timestamps <now…>; other timestamps (due dates, schedules) compare to the minute. The run exits 1
on a difference ACCEPTED_CHANGES does not explain or a step either stack answers with a 5xx. Both
stacks are stopped and their databases dropped at the end unless --keep-up.

    mise db:differential                       # boot both, diff, tear down
    mise db:differential -- --keep-up          # leave both stacks running
    mise db:differential -- --baseline-url http://localhost:9110 --candidate-url http://localhost:8290

The full report (every step's status and differing paths) is written to --report.
"""

from __future__ import annotations

import argparse
import base64
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import cast
import uuid

import httpx
from standardwebhooks.webhooks import Webhook

from app.constants.auth import BOT_API_KEY_HEADER
from app.constants.briefing import EditionFamily
from app.models.webhook_models import DodoPaymentData, DodoWebhookEventType
from scripts.analytics_ops.dodo_webhook import (
    DODO_WEBHOOK_PATH,
    DodoEventData,
    dodo_payment_events,
    signed_dodo_webhook,
)

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
Captures = dict[str, str]
PathKey = tuple[str | int, ...]

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BASELINE_DIR = Path(tempfile.gettempdir()) / "gaia-db-differential-baseline"
DEFAULT_REPORT = REPO_ROOT / ".agents" / "db-migration" / "differential-report.json"
API_PREFIX = "/api/v1"
REQUEST_TIMEOUT_S = 60.0
WAIT_DEADLINE_S = 90.0
WAIT_POLL_S = 1.0
#: Moving the brief schedule re-arms today's missed brief about two minutes out.
BRIEF_WAIT_S = 240.0
#: A timestamp this close to the run is run-time volatile; one further out is an input or derived
#: from the run's clock (a default expiry), so it compares to the minute.
VOLATILE_WINDOW = timedelta(days=2)
MISSING = "<missing>"

EMAIL_SINK_PORT = 18925
#: Placeholder config both stacks need to boot under the dev bypass; none is a real credential.
BOOT_ENV = {
    "WORKOS_API_KEY": "sk_test_db_differential",  # pragma: allowlist secret
    "WORKOS_CLIENT_ID": "client_db_differential",
    "WORKOS_COOKIE_PASSWORD": "db-differential-cookie-password-0123456789",  # pragma: allowlist secret
    "BROWSER_TAKEOVER_TOKEN_SECRET": "db-differential-takeover-secret-0123456789abcdef",  # pragma: allowlist secret
    "MONGO_DB": "mongodb://localhost:27017",
    "BLOB_STORE": "local",
    "LOCAL_FILE_STORAGE_PATH": "/Volumes/gaia-db-differential-files",
    # The key the bots send in X-Bot-API-Key, and the secret Dodo signs payment webhooks with.
    "GAIA_BOT_API_KEY": "db-differential-bot-key",  # pragma: allowlist secret
    "BOT_SESSION_TOKEN_SECRET": "db-differential-bot-session-secret-0123456789",  # pragma: allowlist secret
    # Email goes to the harness's local sink, never Resend: master sends a support request's email
    # before it stores the request, and refuses the request when that send fails.
    "RESEND_API_KEY": "re_db_differential",  # pragma: allowlist secret
    "RESEND_API_URL": f"http://localhost:{EMAIL_SINK_PORT}",
    # A Standard Webhooks secret is whsec_ plus base64; built here so no key-shaped literal ships
    "DODO_WEBHOOK_PAYMENTS_SECRET": "whsec_"
    + base64.b64encode(b"db-differential-dodo-webhook-key").decode(),
}
#: Every daily edition family off but one: a brief's edition is otherwise a random draw.
SINGLE_EDITION_CHOICES: dict[str, JsonValue] = {
    family.value: "favourite" if family is EditionFamily.RECEIPT else "off"
    for family in EditionFamily
    if family is not EditionFamily.WEEKLY
}
BOT_PLATFORM = "telegram"
#: The headers a linked bot user's request carries; {tg_user} is the seeded platform id.
BOT_HEADERS = {
    BOT_API_KEY_HEADER: BOOT_ENV["GAIA_BOT_API_KEY"],
    "X-Bot-Platform": BOT_PLATFORM,
    "X-Bot-Platform-User-Id": "{tg_user}",
}
BOT_SESSION: dict[str, JsonValue] = {
    "platform": BOT_PLATFORM,
    "platform_user_id": "{tg_user}",
    "is_dm": True,
}
LINK_TARGET: dict[str, JsonValue] = {"target": {"type": "todo_deliverable", "id": "{todo_shared}"}}
#: The scripted chat that drives real tool calls: a todo, and a reminder that fires a notification.
#: Braces are doubled: a step's strings are capture templates.
TOOL_CHAT = (
    'add these [[tool:create_todo {{"title": "renew passport"}}]]'
    ' [[tool:create_reminder_tool {{"payload": {{"title": "drink water", "body": "a full glass"}},'
    ' "delay_seconds": 5}}]] [[say:Both are set.]]'
)
#: The local blob store refuses a directory that is not a mounted volume, so both stacks share a RAM
#: disk: one mounted here on macOS, the always-mounted tmpfs at /dev/shm on Linux.
# the harness needs a mounted tmpfs, and only its own throwaway stack writes there
LINUX_SCRATCH_VOLUME = "/dev/shm"  # NOSONAR python:S5443
SCRATCH_VOLUME_NAME = Path(BOOT_ENV["LOCAL_FILE_STORAGE_PATH"]).name
SCRATCH_VOLUME_SECTORS = 131072  # 64 MB of 512-byte sectors

#: Each stack serves its own ports, so a link to the local web app differs only by its port.
_LOCAL_ORIGIN = re.compile(r"http://localhost:\d+")
_ID_KEY = re.compile(r"(^id$|_id$|_ids$|^ids$)")
_ID_VALUE = re.compile(
    r"(?<![0-9a-f])([0-9a-f]{32}|[0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|wf_[0-9a-f]{12})(?![0-9a-f])"
)
#: Clock times whose minute is a hash of the user id (the brief slot), which each stack mints afresh.
_ID_DERIVED_MINUTE_KEYS = frozenset({"daily_brief_lands_at"})
#: A signed token (a bot session JWT): minted per request, so only its presence compares.
_JWT = re.compile(r"^eyJ[\w-]+\.[\w-]+\.[\w-]+$")
_CLOCK_MINUTE = re.compile(r"^(\d{2}):\d{2}(:\d{2})?$")
_TIMESTAMP_BODY = r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?"
_TIMESTAMP = re.compile(f"^{_TIMESTAMP_BODY}$")
#: A timestamp inside a longer string: a tool's JSON output, a card key.
_EMBEDDED_TIMESTAMP = re.compile(_TIMESTAMP_BODY)


@dataclass(frozen=True)
class Step:
    """One request of the scenario; {name} in path, params and body is a capture from an earlier step."""

    name: str
    method: str
    path: str
    body: JsonValue = None
    params: Mapping[str, str] = field(default_factory=dict)
    files: Mapping[str, tuple[str, bytes, str]] | None = None
    form: Mapping[str, str] | None = None
    capture: Mapping[str, PathKey] = field(default_factory=dict)
    unordered: bool = False
    until: str | None = None
    #: How long to poll for until before comparing what came back.
    wait_s: float = WAIT_DEADLINE_S
    headers: Mapping[str, str] = field(default_factory=dict)
    #: Send this run's Dodo event of that type, signed, as the body.
    dodo_event: DodoWebhookEventType | None = None


@dataclass
class Outcome:
    """What one stack answered to one step, normalised."""

    status: int
    body: JsonValue


@dataclass
class Difference:
    """A step whose two answers differ, at one JSON path."""

    step: str
    path: str
    baseline: JsonValue
    candidate: JsonValue

    def key(self) -> tuple[str, str]:
        """Return the (step, path) ACCEPTED_CHANGES is keyed on."""
        return (self.step, self.path)


def _future(days: int, hour: int) -> str:
    return f"{(datetime.now(UTC) + timedelta(days=days)).date().isoformat()}T{hour:02d}:00:00Z"


# Not driven, each needing a live third party: calendar, mail and connected integrations (a real
# Google or Composio account), and checkout, cancel and payment-history (Dodo's API).
def scenario() -> list[Step]:
    """Return the request sequence, in order; every surface that moved off Mongo is reached."""
    due = _future(30, 9)
    remind_at = _future(40, 8)
    remind_later = _future(41, 10)
    return [
        # users, onboarding, preferences
        Step("user.me", "GET", "/user/me", capture={"user": ("user_id",)}),
        # Before onboarding provisions the brief: one edition family left, so both stacks draw it.
        Step(
            "briefings.editions.single",
            "PUT",
            "/briefings/editions",
            body={"choices": SINGLE_EDITION_CHOICES},
        ),
        Step("user.name", "PATCH", "/user/name", form={"name": "Diff User"}),
        Step("user.timezone", "PATCH", "/user/timezone", form={"timezone": "Asia/Kolkata"}),
        Step(
            "user.quiet_hours.set",
            "PATCH",
            "/user/quiet-hours",
            body={"enabled": True, "start_hour": 22, "end_hour": 7},
        ),
        Step("user.quiet_hours.get", "GET", "/user/quiet-hours"),
        Step("user.channel_priority.get", "GET", "/user/chat-channel-priority"),
        Step(
            "user.channel_priority.set",
            "PATCH",
            "/user/chat-channel-priority",
            body={"priority": ["telegram", "slack"]},
        ),
        Step("onboarding.status.before", "GET", "/onboarding/status"),
        Step(
            "onboarding.complete",
            "POST",
            "/onboarding",
            body={
                "profession": "engineer",
                "needs": ["inbox", "reminders"],
                "timezone": "Asia/Kolkata",
                "heard_from": "friend",
            },
        ),
        Step(
            "onboarding.preferences",
            "PATCH",
            "/onboarding/preferences",
            body={"response_style": "concise", "profession": "designer"},
        ),
        Step(
            "onboarding.phase",
            "POST",
            "/onboarding/phase",
            body={"phase": "first_chat_opened"},
        ),
        Step("onboarding.status.after", "GET", "/onboarding/status"),
        Step("onboarding.personalization", "GET", "/onboarding/personalization"),
        Step("user.first_steps", "GET", "/user/first-steps"),
        Step(
            "approvals.preferences.set",
            "PUT",
            "/approvals/preferences",
            body={"mode": "always_ask"},
        ),
        Step("approvals.preferences.get", "GET", "/approvals/preferences"),
        Step("user.me.after", "GET", "/user/me"),
        # projects, todos, subtasks
        Step(
            "projects.create",
            "POST",
            "/projects",
            body={"name": "Home", "color": "#00aa00", "description": "chores"},
            capture={"project": ("id",)},
        ),
        Step(
            "projects.create.second",
            "POST",
            "/projects",
            body={"name": "Work"},
            capture={"project2": ("id",)},
        ),
        Step("projects.update", "PUT", "/projects/{project}", body={"name": "House"}),
        Step(
            "todos.create.plain",
            "POST",
            "/todos",
            body={"title": "buy milk"},
            capture={"todo_plain": ("id",)},
        ),
        Step(
            "todos.create.full",
            "POST",
            "/todos",
            body={
                "title": "file taxes",
                "description": "by month end",
                "labels": ["money", "admin"],
                "priority": "high",
                "due_date": due,
                "due_date_timezone": "Asia/Kolkata",
                "project_id": "{project}",
            },
            capture={"todo_full": ("id",)},
        ),
        Step(
            "todos.create.third",
            "POST",
            "/todos",
            body={"title": "call mom", "priority": "low", "project_id": "{project}"},
            capture={"todo_third": ("id",)},
        ),
        Step(
            "subtasks.add",
            "POST",
            "/todos/{todo_full}/subtasks",
            body={"title": "gather receipts"},
            capture={"subtask": ("subtasks", 0, "id")},
        ),
        Step(
            "subtasks.add.second",
            "POST",
            "/todos/{todo_full}/subtasks",
            body={"title": "fill form"},
        ),
        Step(
            "subtasks.update",
            "PUT",
            "/todos/{todo_full}/subtasks/{subtask}",
            body={"title": "gather all receipts"},
        ),
        Step("subtasks.toggle", "POST", "/todos/{todo_full}/subtasks/{subtask}/toggle"),
        Step("todos.get", "GET", "/todos/{todo_full}"),
        Step(
            "todos.update",
            "PUT",
            "/todos/{todo_plain}",
            body={"title": "buy oat milk", "labels": ["groceries"], "priority": "medium"},
        ),
        Step("todos.complete", "PUT", "/todos/{todo_third}", body={"completed": True}),
        Step("todos.list", "GET", "/todos"),
        Step("todos.list.project", "GET", "/todos", params={"project_id": "{project}"}),
        Step("todos.list.completed", "GET", "/todos", params={"completed": "true"}),
        Step("todos.list.search", "GET", "/todos", params={"q": "taxes", "mode": "text"}),
        Step("todos.list.priority", "GET", "/todos", params={"priority": "high"}),
        Step("todos.list.due", "GET", "/todos", params={"has_due_date": "true"}),
        Step("todos.counts", "GET", "/todos/counts"),
        Step("todos.labels", "GET", "/todos/labels", unordered=True),
        Step("projects.list", "GET", "/projects", unordered=True),
        Step(
            "todos.bulk.update",
            "PUT",
            "/todos/bulk",
            body={"todo_ids": ["{todo_plain}", "{todo_full}"], "updates": {"priority": "low"}},
        ),
        Step(
            "todos.bulk.move",
            "POST",
            "/todos/bulk/move",
            body={"todo_ids": ["{todo_plain}"], "project_id": "{project2}"},
        ),
        Step(
            "todos.bulk.complete",
            "POST",
            "/todos/bulk/complete",
            body=["{todo_plain}", "{todo_full}"],
        ),
        Step("todos.list.after_bulk", "GET", "/todos", params={"completed": "true"}),
        Step("subtasks.delete", "DELETE", "/todos/{todo_full}/subtasks/{subtask}"),
        Step("todos.get.missing", "GET", "/todos/000000000000000000000000"),
        Step("todos.delete", "DELETE", "/todos/{todo_third}"),
        Step("todos.get.deleted", "GET", "/todos/{todo_third}"),
        Step("todos.bulk.delete", "DELETE", "/todos/bulk", body=["{todo_plain}"]),
        Step("projects.delete", "DELETE", "/projects/{project2}"),
        Step("projects.list.after_delete", "GET", "/projects", unordered=True),
        # reminders
        Step(
            "reminders.cron.valid",
            "GET",
            "/reminders/cron/validate",
            params={"expression": "0 9 * * 1"},
        ),
        Step(
            "reminders.cron.invalid",
            "GET",
            "/reminders/cron/validate",
            params={"expression": "not a cron"},
        ),
        Step(
            "reminders.create",
            "POST",
            "/reminders",
            body={
                "agent": "static",
                "payload": {"title": "stand up", "body": "stretch"},
                "scheduled_at": remind_at,
            },
            capture={"reminder": ("id",)},
        ),
        Step(
            "reminders.create.repeat",
            "POST",
            "/reminders",
            body={
                "agent": "static",
                "payload": {"title": "water", "body": "drink"},
                "repeat": "0 9 * * *",
                "max_occurrences": 5,
                "timezone": "Asia/Kolkata",
            },
            capture={"reminder_repeat": ("id",)},
        ),
        Step("reminders.get", "GET", "/reminders/{reminder}"),
        Step(
            "reminders.update",
            "PUT",
            "/reminders/{reminder}",
            body={
                "scheduled_at": remind_later,
                "payload": {"title": "stand up!", "body": "stretch more"},
            },
        ),
        Step("reminders.pause", "POST", "/reminders/{reminder_repeat}/pause"),
        Step("reminders.list.paused", "GET", "/reminders", params={"status": "paused"}),
        Step("reminders.resume", "POST", "/reminders/{reminder_repeat}/resume"),
        Step("reminders.list", "GET", "/reminders", unordered=True),
        Step("reminders.delete", "DELETE", "/reminders/{reminder}"),
        Step("reminders.get.deleted", "GET", "/reminders/{reminder}"),
        # notes
        Step(
            "notes.create",
            "POST",
            "/notes",
            body={"content": "<p>pin code 1234</p>", "plaintext": "pin code 1234"},
            capture={"note": ("id",)},
        ),
        Step("notes.get", "GET", "/notes/{note}"),
        Step(
            "notes.update",
            "PUT",
            "/notes/{note}",
            body={"content": "<p>pin code 5678</p>", "plaintext": "pin code 5678"},
        ),
        Step("notes.list", "GET", "/notes"),
        Step("notes.delete", "DELETE", "/notes/{note}"),
        Step("notes.get.deleted", "GET", "/notes/{note}"),
        # workflows
        Step(
            "workflows.create",
            "POST",
            "/workflows",
            body={
                "title": "Morning digest",
                "prompt": "summarise my inbox",
                "trigger_config": {"type": "manual"},
                "delivery": "now",
            },
            capture={"workflow": ("workflow", "id")},
        ),
        Step(
            "workflows.create.scheduled",
            "POST",
            "/workflows",
            body={
                "title": "Weekly review",
                "prompt": "review my week",
                "trigger_config": {
                    "type": "schedule",
                    "cron_expression": "0 18 * * 5",
                    "timezone": "Asia/Kolkata",
                },
                "delivery": "brief",
            },
            capture={"workflow_sched": ("workflow", "id")},
        ),
        Step("workflows.get", "GET", "/workflows/{workflow}"),
        Step(
            "workflows.update",
            "PUT",
            "/workflows/{workflow}",
            body={"title": "Morning brief", "description": "daily"},
        ),
        Step("workflows.deactivate", "POST", "/workflows/{workflow_sched}/deactivate"),
        Step("workflows.activate", "POST", "/workflows/{workflow_sched}/activate"),
        Step("workflows.status", "GET", "/workflows/{workflow}/status"),
        Step("workflows.executions", "GET", "/workflows/{workflow}/executions"),
        Step("workflows.list", "GET", "/workflows", unordered=True),
        Step("workflows.delete", "DELETE", "/workflows/{workflow}"),
        Step("workflows.get.deleted", "GET", "/workflows/{workflow}"),
        # notifications
        Step("notifications.list", "GET", "/notifications"),
        Step("notifications.mark_all_read", "POST", "/notifications/mark-all-read"),
        Step("notifications.channels.get", "GET", "/notifications/preferences/channels"),
        Step(
            "notifications.channels.set",
            "PUT",
            "/notifications/preferences/channels",
            body={"email": False, "telegram": True},
        ),
        Step("notifications.channels.after", "GET", "/notifications/preferences/channels"),
        Step("notifications.get.missing", "GET", "/notifications/000000000000000000000000"),
        # files metadata
        Step(
            "files.upload",
            "POST",
            "/upload",
            files={"file": ("notes.txt", b"differential harness\n", "text/plain")},
            capture={"file": ("fileId",)},
        ),
        Step(
            "files.update",
            "PUT",
            "/{file}",
            body={"description": "harness file", "filename": "renamed.txt"},
        ),
        Step("files.delete", "DELETE", "/{file}"),
        # payments, integrations
        Step("payments.plans", "GET", "/payments/plans"),
        Step("payments.subscription_status", "GET", "/payments/subscription-status"),
        Step("payments.discount_codes", "GET", "/payments/discount-codes"),
        Step("integrations.config", "GET", "/integrations/config"),
        Step("integrations.me", "GET", "/integrations/me"),
        Step("integrations.marketplace", "GET", "/integrations/marketplace"),
        Step("usage.summary", "GET", "/usage/summary"),
        Step("platform_links.list", "GET", "/platform-links"),
        # instructions, skills
        Step("instructions.get", "GET", "/instructions/global"),
        Step(
            "instructions.update",
            "PUT",
            "/instructions/global",
            body={"content": "Answer in short sentences.", "base_revision": 0},
        ),
        Step("instructions.get.after", "GET", "/instructions/global"),
        Step(
            "instructions.update.stale",
            "PUT",
            "/instructions/global",
            body={"content": "Lost edit.", "base_revision": 0},
        ),
        Step("skills.list", "GET", "/skills"),
        # memory
        Step("memory.documents", "GET", "/memory/documents"),
        Step(
            "memory.documents.update",
            "PUT",
            "/memory/documents/user_md",
            body={"content": "# User\n\nPrefers mornings."},
        ),
        Step("memory.documents.after", "GET", "/memory/documents"),
        Step(
            "memory.create",
            "POST",
            "/memory",
            body={"content": "Diff User drinks oat milk", "category_path": "preferences"},
        ),
        Step("memory.list", "GET", "/memory"),
        Step("memory.overview", "GET", "/memory/overview"),
        # briefings
        Step("briefings.list", "GET", "/briefings"),
        Step("briefings.schedule", "GET", "/briefings/schedule"),
        Step(
            "briefings.schedule.update",
            "PUT",
            "/briefings/schedule",
            body={
                "daily": {"enabled": True, "days": "weekdays", "hour": 7, "channels": ["email"]},
                "weekly": {"enabled": False, "channels": []},
            },
        ),
        Step("briefings.schedule.after", "GET", "/briefings/schedule"),
        Step("briefings.editions", "GET", "/briefings/editions"),
        Step("briefings.postmarks", "GET", "/briefings/postmarks"),
        Step("briefings.get.missing", "GET", "/briefings/000000000000000000000000"),
        # conversations
        Step(
            "conversations.create",
            "POST",
            "/conversations",
            body={"conversation_id": "{conv}", "source": "web", "description": "harness chat"},
        ),
        Step(
            "conversations.send",
            "POST",
            "/conversations/{conv}/messages",
            body={"message_id": "{msg}", "text": "hi [[say:hello from the differential harness]]"},
        ),
        Step(
            "conversations.entries",
            "GET",
            "/conversations/{conv}/entries",
            params={"before_seq": "1000000"},
            until="bubbles",
            capture={"reply": ("items", 1, "id")},
        ),
        Step("conversations.get", "GET", "/conversations/{conv}"),
        Step(
            "feedback.reply",
            "POST",
            "/messages/{reply}/feedback",
            body={"is_positive": True},
        ),
        Step("conversations.star", "PUT", "/conversations/{conv}/star", body={"starred": True}),
        Step(
            "conversations.describe",
            "PUT",
            "/conversations/{conv}/description",
            body={"description": "renamed chat"},
        ),
        Step("conversations.unread", "PATCH", "/conversations/{conv}/unread"),
        Step("conversations.read", "PATCH", "/conversations/{conv}/read"),
        Step("conversations.list", "GET", "/conversations"),
        Step("conversations.get.missing", "GET", "/conversations/{missing_conv}"),
        Step("conversations.delete", "DELETE", "/conversations/{conv}"),
        Step("conversations.list.after_delete", "GET", "/conversations"),
        *_chat_tool_steps(),
        *_bot_steps(),
        *_brief_steps(),
        *_payment_steps(),
        *_link_steps(),
        *_support_steps(),
        # Calendar and mail need a connected Google account; both refuse a user without one alike.
        Step("calendar.preferences.unconnected", "GET", "/calendar/preferences"),
        Step("mail.search.unconnected", "GET", "/gmail/search", params={"query": "invoice"}),
    ]


def _chat_tool_steps() -> list[Step]:
    """A chat turn whose scripted model calls real tools; the reminder it sets fires a notification."""
    return [
        Step(
            "chat_tools.create",
            "POST",
            "/conversations",
            body={"conversation_id": "{conv_tools}", "source": "web", "description": "tool chat"},
        ),
        Step(
            "chat_tools.send",
            "POST",
            "/conversations/{conv_tools}/messages",
            body={"message_id": "{msg_tools}", "text": TOOL_CHAT},
        ),
        Step(
            "chat_tools.entries",
            "GET",
            "/conversations/{conv_tools}/entries",
            params={"before_seq": "1000000"},
            until="bubbles",
        ),
        Step("chat_tools.todos", "GET", "/todos", params={"q": "passport", "mode": "text"}),
        Step(
            "notifications.list.content",
            "GET",
            "/notifications",
            # Postgres lists a notification while its channels are still sending; wait for the end.
            params={"status": "delivered"},
            until="drink water",
            capture={"notification": ("notifications", 0, "id")},
        ),
        Step("notifications.get", "GET", "/notifications/{notification}"),
        Step("notifications.read", "POST", "/notifications/{notification}/read"),
        Step(
            "notifications.bulk.archive",
            "POST",
            "/notifications/bulk-actions",
            body={"notification_ids": ["{notification}"], "action": "archive"},
        ),
        Step("notifications.list.after_archive", "GET", "/notifications"),
        Step("chat_tools.reminders", "GET", "/reminders", unordered=True),
    ]


def _bot_steps() -> list[Step]:
    """Link a telegram account, then drive the bot routes with the bot key as the bots do."""
    return [
        Step(
            "bot.link",
            "POST",
            "/dev/seed",
            body={"email": "{email}", "platform_links": [BOT_PLATFORM]},
            capture={"tg_user": ("platform_user_ids", BOT_PLATFORM)},
        ),
        Step("bot.auth_status", "GET", "/bot/auth-status/telegram/{tg_user}", headers=BOT_HEADERS),
        Step(
            "bot.auth_status.unlinked",
            "GET",
            "/bot/auth-status/telegram/nobody",
            headers=BOT_HEADERS,
        ),
        Step(
            "bot.auth_status.bad_key",
            "GET",
            "/bot/auth-status/telegram/{tg_user}",
            headers={**BOT_HEADERS, BOT_API_KEY_HEADER: "not-the-key"},
        ),
        Step("bot.settings", "GET", "/bot/settings/telegram/{tg_user}", headers=BOT_HEADERS),
        Step("bot.linked_users", "GET", "/bot/linked-users/telegram", headers=BOT_HEADERS),
        Step(
            "bot.messages",
            "POST",
            "/bot/messages",
            headers=BOT_HEADERS,
            body={**BOT_SESSION, "message": "hi [[say:hello from the bot harness]]"},
            capture={"bot_conv": ("conversation_id",)},
        ),
        Step(
            "bot.entries",
            "GET",
            "/conversations/{bot_conv}/entries",
            params={"before_seq": "1000000"},
            until="bubbles",
        ),
        Step(
            "bot.conversations.active",
            "GET",
            "/bot/conversations/active",
            params={"platform": BOT_PLATFORM},
            headers=BOT_HEADERS,
        ),
        Step(
            "bot.delivered",
            "PUT",
            "/bot/conversations/{bot_conv}/delivered",
            headers=BOT_HEADERS,
            body={"platform": BOT_PLATFORM, "delivered_seq": 2},
        ),
        Step("bot.stop", "POST", "/bot/stop", headers=BOT_HEADERS, body=BOT_SESSION),
        Step(
            "bot.reset_session", "POST", "/bot/reset-session", headers=BOT_HEADERS, body=BOT_SESSION
        ),
        Step("bot.unlink", "POST", "/bot/unlink", headers=BOT_HEADERS),
        Step(
            "bot.auth_status.after_unlink",
            "GET",
            "/bot/auth-status/telegram/{tg_user}",
            headers=BOT_HEADERS,
        ),
        Step("platform_links.after_unlink", "GET", "/platform-links"),
    ]


def _brief_steps() -> list[Step]:
    """Read the brief the schedule move generated on the scripted model, then re-run it."""
    return [
        Step(
            "briefings.list.generated",
            "GET",
            "/briefings",
            until="briefing_id",
            wait_s=BRIEF_WAIT_S,
            capture={"briefing": ("briefings", 0, "briefing_id")},
        ),
        Step("briefings.get", "GET", "/briefings/{briefing}"),
        Step("briefings.get.reopened", "GET", "/briefings/{briefing}"),
        Step("briefings.generate.again", "POST", "/dev/briefing/daily/{email}"),
        Step(
            "briefings.editions.update",
            "PUT",
            "/briefings/editions",
            body={"choices": {**SINGLE_EDITION_CHOICES, "swiss": "on"}},
        ),
        Step("briefings.editions.after", "GET", "/briefings/editions"),
        Step("briefings.list.after", "GET", "/briefings"),
    ]


def _payment_steps() -> list[Step]:
    """Deliver Dodo's signed webhooks for a Pro purchase, then read what the user now holds."""
    return [
        Step(
            "payments.webhook.subscription_active",
            "POST",
            DODO_WEBHOOK_PATH,
            dodo_event=DodoWebhookEventType.SUBSCRIPTION_ACTIVE,
        ),
        Step(
            "payments.webhook.payment_succeeded",
            "POST",
            DODO_WEBHOOK_PATH,
            dodo_event=DodoWebhookEventType.PAYMENT_SUCCEEDED,
        ),
        Step(
            "payments.webhook.bad_signature",
            "POST",
            DODO_WEBHOOK_PATH,
            body={"type": "subscription.active"},
            headers={
                "webhook-id": "forged",
                "webhook-timestamp": "0",
                "webhook-signature": "v1,Zm9yZ2Vk",
            },
        ),
        Step("payments.verify", "POST", "/payments/verify-payment", body={}),
        Step("payments.subscription_status.after_webhook", "GET", "/payments/subscription-status"),
    ]


def _link_steps() -> list[Step]:
    """Share a todo through a short link, open, narrow, rotate and revoke it."""
    return [
        Step(
            "links.todo",
            "POST",
            "/todos",
            body={"title": "shared chore"},
            capture={"todo_shared": ("id",)},
        ),
        Step("links.state.before", "POST", "/l/state", body=LINK_TARGET),
        Step("links.create", "POST", "/l", body=LINK_TARGET, capture={"slug": ("slug",)}),
        Step("links.state", "POST", "/l/state", body=LINK_TARGET),
        Step("links.get", "GET", "/l/{slug}"),
        Step("links.meta", "GET", "/l/{slug}/meta"),
        Step("links.opened", "POST", "/l/{slug}/opened"),
        Step("links.update", "PATCH", "/l/{slug}", body={"access": "owner"}),
        Step("links.rotate", "POST", "/l/{slug}/rotate", capture={"slug2": ("slug",)}),
        Step("links.get.rotated_away", "GET", "/l/{slug}"),
        Step("links.unshare", "POST", "/l/unshare", body=LINK_TARGET),
        Step("links.get.unshared", "GET", "/l/{slug2}"),
        Step("links.get.missing", "GET", "/l/nosuchslug"),
    ]


def _support_steps() -> list[Step]:
    """File a support request and rate a reply."""
    return [
        Step(
            "support.create",
            "POST",
            "/support/requests",
            body={
                "type": "support",
                "title": "Cannot find export",
                "description": "Where is the export button for my todos?",
            },
        ),
        Step("support.list", "GET", "/support/requests/my"),
        Step("support.rate_limit", "GET", "/support/rate-limit-status"),
        Step(
            "feedback.missing_message",
            "POST",
            "/messages/{missing_conv}/feedback",
            body={"is_positive": True},
        ),
    ]


#: (step, path) -> why the two stacks are meant to differ there. Anything else is a regression.
_NOTE_FIELDS_DROPPED = (
    "notes run on Postgres (910c1baec0): title and description left NoteResponse; nothing wrote"
    " them and no client read them, so master's always-null keys are simply gone"
)
_DODO_FIELDS_KEPT = (
    "billing runs on Postgres (b78cb390b5): the subscription row keeps Dodo's period, frequency"
    " and checkout metadata, so the status response gains these optional fields (null on a dev grant)"
)
_EMAIL_MEMORY_FLAG_DERIVED = (
    "users run on Postgres: email_memory_processed is derived from email_memory_processed_at, so a"
    " user not yet processed reads false where master omitted the never-written key; no client reads it"
)
_FILE_ROW_ID_DROPPED = (
    "files run on Postgres: a file row is keyed by its file_id and has no row id, so the update"
    " response no longer carries master's Mongo _id; no client calls the update endpoint"
)
_USER_DEFAULTS_STORED = (
    "users run on Postgres: these columns are NOT NULL with a default, so an unset value reads as its"
    " default where master's Mongo document omitted the key"
)
_USER_LOGIN_RECORDED = (
    "users run on Postgres: sign-in stamps last_login_at (master never wrote it), so it reads as"
    " the login time where master omitted it"
)
_PICTURE_BLANK_IS_NULL = (
    "users run on Postgres: an unset picture is NULL, not master's empty string, and the response"
    " leaves a null key out"
)
_WORKFLOW_COPIES_DROPPED = (
    "workflows run on Postgres (9f683b0c2d, 866c5ac743): the schedule lives in trigger_config alone, and"
    " the step index, execution logs and enabled copy nothing wrote or read are gone"
)
_NOTE_AUTO_CREATED_DROPPED = (
    "notes run on Postgres (df47375c92): auto_created is a dead field nothing wrote, so master's"
    " always-false key is gone"
)
_REMINDER_AGENT_DROPPED = (
    "reminders run on Postgres (1bd2c379ce): the single agent type 'static' left the model, so the"
    " request no longer needs it and the response no longer carries it"
)
_NULL_BOOLEAN_DEFAULTS = (
    "Postgres columns are NOT NULL booleans defaulting to false, where master's Mongo document"
    " answered null for a flag never set"
)
_NULL_KEY_SERIALISED = (
    "Postgres answers an unset optional column as an explicit null where Mongo omitted the key"
)
_UTC_SUFFIX = (
    "Postgres timestamps serialise their UTC offset as Z where master's Mongo ones wrote +00:00"
)
_MEMORY_SOURCE_TYPED = (
    "memories run on Postgres (513dbf6b54): the untyped source_id became source_conversation_id, a"
    " real reference nulled when its conversation is deleted; no client reads either key"
)
_NOTIFICATION_CHANNELS_BY_TYPE = (
    "notifications run on Postgres (83a4972f8f): each channel's outcome is a row keyed by"
    " (notification, channel) that keeps no delivery order, so channels list sorted by type where"
    " master's document kept the order they were sent in; the web only tests membership"
)
_NOTIFICATION_DEAD_FIELDS = (
    "notifications run on Postgres (df47375c92): archived_at (written on archive, read by nothing; the"
    " archived status carries the fact), a channel's retry_count and the request's scheduled_for"
    " (never written) are gone from the stored record"
)
_SUPPORT_DEAD_FIELDS = (
    "support requests run on Postgres (df984802f5, 4c72356b61): priority (always medium), tags and"
    " resolved_at (never written) and metadata (a constant source) were dead columns, dropped;"
    " no client reads them"
)
_DEV_SEED_NOTIFICATIONS = (
    "the dev seed (a dev-only route) gained in-app notification seeding on this branch, so its summary"
    " counts the notifications it created"
)
_CREATED_AT_TYPED = (
    "conversation createdAt and the bot's account_created_at are datetimes (#2182), which Pydantic"
    " writes with Z where the hand-written isoformat() wrote +00:00; the instant is unchanged"
)
_SUBSCRIPTION_STATUS_STEPS = (
    "payments.subscription_status",
    "payments.subscription_status.after_webhook",
)
ACCEPTED_CHANGES: dict[tuple[str, str], str] = {
    **dict.fromkeys(
        (
            ("conversations.create", "$.createdAt"),
            ("conversations.get", "$.createdAt"),
            ("conversations.list", "$.conversations[0].createdAt"),
            ("chat_tools.create", "$.createdAt"),
            ("bot.settings", "$.account_created_at"),
        ),
        _CREATED_AT_TYPED,
    ),
    **{
        ("memory.list", f"$.memories[0].{field}"): _MEMORY_SOURCE_TYPED
        for field in ("source_id", "source_conversation_id")
    },
    ("user.me", "$.email_memory_processed"): _EMAIL_MEMORY_FLAG_DERIVED,
    ("user.me.after", "$.email_memory_processed"): _EMAIL_MEMORY_FLAG_DERIVED,
    ("files.update", "$.id"): _FILE_ROW_ID_DROPPED,
    ("reminders.list.paused", "$[0].agent"): _REMINDER_AGENT_DROPPED,
    **{("reminders.list", f"$[{index}].agent"): _REMINDER_AGENT_DROPPED for index in (0, 1)},
    **{
        (step, "$.agent"): _REMINDER_AGENT_DROPPED
        for step in (
            "reminders.create",
            "reminders.create.repeat",
            "reminders.get",
            "reminders.update",
            "reminders.pause",
            "reminders.resume",
            "reminders.get.deleted",
        )
    },
    ("conversations.get", "$.starred"): _NULL_BOOLEAN_DEFAULTS,
    ("user.name", "$.picture"): _PICTURE_BLANK_IS_NULL,
    **{
        (step, f"$.{field}"): reason
        for step in ("user.me", "user.me.after")
        for field, reason in (
            ("inactive_email_count", _USER_DEFAULTS_STORED),
            ("last_login_at", _USER_LOGIN_RECORDED),
            ("picture", _PICTURE_BLANK_IS_NULL),
        )
    },
    **{
        ("user.me.after", f"$.hil_preferences.{field}"): _USER_DEFAULTS_STORED
        for field in ("never_auto_tools", "standing_permissions", "tool_overrides")
    },
    **{
        (step, f"{prefix}.auto_created"): _NOTE_AUTO_CREATED_DROPPED
        for step, prefix in (
            ("notes.create", "$"),
            ("notes.get", "$"),
            ("notes.update", "$"),
            ("notes.list", "$[0]"),
        )
    },
    **{
        (step, f"$.workflow.{field}"): _WORKFLOW_COPIES_DROPPED
        for step in (
            "workflows.create",
            "workflows.create.scheduled",
            "workflows.get",
            "workflows.update",
            "workflows.deactivate",
            "workflows.activate",
        )
        for field in (
            "current_step_index",
            "execution_logs",
            "repeat",
            "scheduled_at",
            "trigger_config.enabled",
        )
    },
    **{
        ("workflows.status", f"$.{field}"): _WORKFLOW_COPIES_DROPPED
        for field in ("current_step_index", "logs")
    },
    **{
        ("workflows.list", f"$.workflows[{index}].{field}"): _WORKFLOW_COPIES_DROPPED
        for index in (0, 1)
        for field in (
            "current_step_index",
            "execution_logs",
            "repeat",
            "scheduled_at",
            "trigger_config.enabled",
        )
    },
    # After the webhook too: the status still reads the dev grant, the user's first active row.
    **{
        (step, f"$.subscription.{field}"): reason
        for step in _SUBSCRIPTION_STATUS_STEPS
        for field, reason in (
            ("cancel_at_next_billing_date", _NULL_BOOLEAN_DEFAULTS),
            ("discount_id", _NULL_KEY_SERIALISED),
            ("next_billing_date", _UTC_SUFFIX),
            ("previous_billing_date", _UTC_SUFFIX),
            ("payment_frequency_count", _DODO_FIELDS_KEPT),
            ("subscription_period_count", _DODO_FIELDS_KEPT),
            ("subscription_period_interval", _DODO_FIELDS_KEPT),
        )
    },
    **{
        (step, f"{prefix}.{field}"): _NOTE_FIELDS_DROPPED
        for step, prefix in (
            ("notes.create", "$"),
            ("notes.get", "$"),
            ("notes.update", "$"),
            ("notes.list", "$[0]"),
        )
        for field in ("title", "description")
    },
    **{
        (step, f"{prefix}.channels[{index}].channel_type"): _NOTIFICATION_CHANNELS_BY_TYPE
        for step, prefix in (
            ("notifications.list.content", "$.notifications[0]"),
            ("notifications.get", "$.data"),
            ("notifications.read", "$.data"),
            ("notifications.list.after_archive", "$.notifications[0]"),
        )
        for index in (0, 1)
    },
    **{
        ("notifications.read", path): _NOTIFICATION_DEAD_FIELDS
        for path in (
            "$.data.archived_at",
            "$.data.channels[0].retry_count",
            "$.data.channels[1].retry_count",
            "$.data.original_request.scheduled_for",
        )
    },
    **{
        ("chat_tools.reminders", f"$[{index}].agent"): _REMINDER_AGENT_DROPPED
        for index in (0, 1, 2)
    },
    **{
        (step, f"{prefix}.{field}"): _SUPPORT_DEAD_FIELDS
        for step, prefix in (
            ("support.create", "$.support_request"),
            ("support.list", "$.requests[0]"),
        )
        for field in ("metadata", "priority", "resolved_at", "tags")
    },
    ("bot.link", "$.notifications_created"): _DEV_SEED_NOTIFICATIONS,
    ("bot.settings", "$.profile_image_url"): _PICTURE_BLANK_IS_NULL,
}


def _substitute(value: JsonValue, captures: Captures) -> JsonValue:
    if isinstance(value, str):
        return value.format_map(captures) if "{" in value else value
    if isinstance(value, list):
        return [_substitute(item, captures) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, captures) for key, item in value.items()}
    return value


def _dig(body: JsonValue, path: PathKey) -> str:
    node = body
    for key in path:
        match key, node:
            case int(), list():
                node = node[key]
            case str(), dict():
                node = node[key]
            case _:
                raise KeyError(f"no {key!r} in {json.dumps(node)[:200]}")
    if not isinstance(node, str):
        raise TypeError(f"capture {path} is {node!r}, not an id string")
    return node


class Normaliser:
    """Replaces one stack's volatile values with stable tokens, so two stacks' answers compare."""

    def __init__(self, captures: Captures, started: datetime) -> None:
        self._names = {value: name for name, value in captures.items()}
        #: Captured values no id pattern finds inside a longer string (a link slug in its URL).
        self._embedded: dict[str, str] = {}
        self._started = started

    def remember(self, name: str, value: str) -> None:
        """Name a captured id, so it reads <name> wherever it appears afterwards."""
        self._names[value] = name
        if not _ID_VALUE.fullmatch(value):
            self._embedded[value] = name

    def _id(self, value: str) -> str:
        return f"<{self._names[value]}>" if value in self._names else "<id>"

    def _string(self, value: str) -> str:
        stamp = _TIMESTAMP.match(value)
        if stamp:
            return self._timestamp(stamp)
        if value in self._names:
            return self._id(value)
        if _JWT.match(value):
            return "<jwt>"
        local = _LOCAL_ORIGIN.sub("<local-origin>", value)
        for embedded, name in self._embedded.items():
            local = local.replace(embedded, f"<{name}>")
        local = _EMBEDDED_TIMESTAMP.sub(self._timestamp, local)
        return _ID_VALUE.sub(lambda found: self._id(found.group(0)), local)

    def _timestamp(self, stamp: re.Match[str]) -> str:
        zone = stamp.group(4) or ""
        parsed = datetime.fromisoformat(
            f"{stamp.group(1)}T{stamp.group(2)}{zone.replace('Z', '+00:00')}"
        )
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        if abs(parsed - self._started) > VOLATILE_WINDOW:
            return f"{parsed.astimezone(UTC):%Y-%m-%dT%H:%M} [{zone or 'naive'}]"
        return f"<now {zone or 'naive'}>"

    def __call__(self, value: JsonValue, key: str = "") -> JsonValue:
        """Return value with ids and run-time timestamps replaced, recursively."""
        if isinstance(value, str):
            if key in _ID_DERIVED_MINUTE_KEYS:
                return _CLOCK_MINUTE.sub(r"\1:<slot>", value)
            return self._id(value) if _ID_KEY.search(key) and value else self._string(value)
        if isinstance(value, list):
            return [self(item, key) for item in value]
        if isinstance(value, dict):
            return {self._key(name): self(item, name) for name, item in value.items()}
        return value

    def _key(self, name: str) -> str:
        """Return a key that is itself an id (a bulk result keyed by notification) as its token."""
        return self._id(name) if _ID_VALUE.fullmatch(name) else name


def _sorted_lists(value: JsonValue) -> JsonValue:
    if isinstance(value, list):
        return sorted(
            (_sorted_lists(item) for item in value),
            key=lambda item: json.dumps(item, sort_keys=True),
        )
    if isinstance(value, dict):
        return {key: _sorted_lists(item) for key, item in value.items()}
    return value


def _decode(response: httpx.Response) -> JsonValue:
    if not response.content:
        return None
    try:
        return cast(JsonValue, response.json())
    except ValueError:
        return f"<non-json {response.headers.get('content-type', '?')}: {response.text[:200]}>"


class StackDriver:
    """Runs the scenario against one API as one freshly minted user."""

    def __init__(self, label: str, base_url: str, email: str, started: datetime) -> None:
        self.label = label
        # a dev harness, run by the operator on their own arguments
        self._client = httpx.Client(  # NOSONAR
            base_url=base_url + API_PREFIX, timeout=REQUEST_TIMEOUT_S, headers={"X-Dev-User": email}
        )
        self._email = email
        self.captures: Captures = {
            name: str(uuid.uuid4())
            for name in ("conv", "msg", "missing_conv", "conv_tools", "msg_tools")
        }
        self._normalise = Normaliser(self.captures, started)
        self.captures["email"] = email
        self._dodo_events: dict[DodoWebhookEventType, DodoEventData] = {}

    def mint_user(self) -> None:
        """Create the run's user with Pro through the real signup path."""
        for path, body in (
            ("/dev/users", {"email": self._email, "name": "Diff User"}),
            ("/dev/seed", {"email": self._email, "pro": True}),
        ):
            response = self._client.post(path, json=body)
            if response.status_code != httpx.codes.OK:
                raise RuntimeError(
                    f"{self.label}: {path} answered {response.status_code}: {response.text[:300]}"
                )

    def run(self, step: Step) -> Outcome:
        """Send one step, wait for its condition if it has one, record its captures, return the normalised answer."""
        deadline = time.monotonic() + step.wait_s
        while True:
            response = self._send(step)
            if step.until is None or step.until in response.text or time.monotonic() > deadline:
                break
            time.sleep(WAIT_POLL_S)
        body = _decode(response)
        if response.is_success:
            for name, path in step.capture.items():
                try:
                    self.captures[name] = _dig(body, path)
                except (KeyError, IndexError, TypeError) as missing:
                    # Reported like a step that errored, so the run still writes its report.
                    return Outcome(599, {"harness": f"capture {name!r} failed: {missing}"})
                self._normalise.remember(name, self.captures[name])
        normalised = self._normalise(body)
        return Outcome(
            response.status_code, _sorted_lists(normalised) if step.unordered else normalised
        )

    def _send(self, step: Step) -> httpx.Response:
        try:
            path = step.path.format_map(self.captures)
        except KeyError as missing:
            return httpx.Response(599, json={"harness": f"capture {missing} was never taken"})
        params = {key: value.format_map(self.captures) for key, value in step.params.items()}
        headers = {key: value.format_map(self.captures) for key, value in step.headers.items()}
        body = _substitute(step.body, self.captures)
        if step.dodo_event is not None:
            payload, signed = signed_dodo_webhook(
                Webhook(BOOT_ENV["DODO_WEBHOOK_PAYMENTS_SECRET"]),
                step.dodo_event,
                self._dodo_event(step.dodo_event),
            )
            return self._client.post(DODO_WEBHOOK_PATH, content=payload, headers=signed)
        if headers:
            return self._client.request(
                step.method, path, params=params, json=body, headers=headers
            )
        if step.files is not None:
            return self._client.request(step.method, path, params=params, files=dict(step.files))
        if step.form is not None:
            return self._client.request(step.method, path, params=params, data=dict(step.form))
        if body is None:
            return self._client.request(step.method, path, params=params)
        return self._client.request(step.method, path, params=params, json=body)

    def _dodo_event(self, kind: DodoWebhookEventType) -> DodoEventData:
        """Return this run's Dodo event of one type, built once, its Dodo ids named for the diff."""
        if not self._dodo_events:
            self._dodo_events = dict(dodo_payment_events(self.captures["user"], self._email))
            for data in self._dodo_events.values():
                self._normalise.remember("dodo_subscription", data.subscription_id)
                if isinstance(data, DodoPaymentData):
                    self._normalise.remember("dodo_payment", data.payment_id)
        return self._dodo_events[kind]


def _walk(
    path: str, baseline: JsonValue, candidate: JsonValue
) -> Iterator[tuple[str, JsonValue, JsonValue]]:
    if isinstance(baseline, dict) and isinstance(candidate, dict):
        for key in sorted(set(baseline) | set(candidate)):
            yield from _walk(
                f"{path}.{key}", baseline.get(key, MISSING), candidate.get(key, MISSING)
            )
    elif (
        isinstance(baseline, list)
        and isinstance(candidate, list)
        and len(baseline) == len(candidate)
    ):
        for index, (left, right) in enumerate(zip(baseline, candidate, strict=True)):
            yield from _walk(f"{path}[{index}]", left, right)
    elif baseline != candidate:
        yield path, baseline, candidate


def differences(step: Step, baseline: Outcome, candidate: Outcome) -> list[Difference]:
    """Return every path where the two stacks' answers to one step differ, the status first."""
    found = (
        []
        if baseline.status == candidate.status
        else [Difference(step.name, "status", baseline.status, candidate.status)]
    )
    found += [
        Difference(step.name, path or "$", left, right)
        for path, left, right in _walk("$", baseline.body, candidate.body)
    ]
    return found


def _run(command: Sequence[str], cwd: Path, env: Mapping[str, str] | None = None) -> None:
    print(f"  [{cwd.name}] $ {' '.join(command)}", flush=True)
    # a dev harness, run by the operator on their own arguments
    subprocess.run(command, cwd=cwd, env={**os.environ, **(env or {})}, check=True)  # NOSONAR


class _EmailSink(BaseHTTPRequestHandler):
    """Accept every email the stacks send through Resend's API, so none leaves this machine."""

    def do_POST(self) -> None:
        """Read the send and answer with a fresh message id, as Resend does."""
        self.rfile.read(int(self.headers.get("content-length", 0)))
        body = json.dumps({"id": str(uuid.uuid4()), "data": []}).encode()
        self.send_response(httpx.codes.OK)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _api_url(checkout: Path) -> str:
    env_file = (checkout / ".env.worktree").read_text()
    port = re.search(r"^API_PORT=(\d+)$", env_file, re.MULTILINE)
    if port is None:
        raise RuntimeError(f"{checkout}/.env.worktree names no API_PORT; run mise run wt:env there")
    return f"http://localhost:{port.group(1)}"


def _ensure_baseline_checkout(directory: Path, ref: str) -> None:
    # a dev harness, run by the operator on their own arguments
    sha = subprocess.run(  # NOSONAR
        ["git", "rev-parse", ref], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()
    if not directory.exists():
        _run(["git", "worktree", "add", "--detach", str(directory), sha], REPO_ROOT)
    else:
        _run(["git", "checkout", "--detach", sha], directory)


def _mount_scratch_volume() -> str | None:
    """Mount a RAM disk for the stacks' files and return its device; on Linux /dev/shm already is one."""
    if sys.platform != "darwin":
        BOOT_ENV["LOCAL_FILE_STORAGE_PATH"] = LINUX_SCRATCH_VOLUME
        return None
    device = subprocess.run(
        ["hdiutil", "attach", "-nomount", f"ram://{SCRATCH_VOLUME_SECTORS}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(
        ["diskutil", "erasevolume", "HFS+", SCRATCH_VOLUME_NAME, device],
        check=True,
        capture_output=True,
    )
    return device


def _boot(checkout: Path) -> str:
    for command in (
        ["mise", "trust", "--quiet"],
        ["mise", "run", "wt:env"],
        ["pnpm", "install", "--frozen-lockfile", "--prefer-offline"],
        ["uv", "sync", "--directory", "apps/api", "--group", "backend", "--quiet"],
    ):
        _run(command, checkout)
    # Purge first: a run killed before its tear-down leaves data that a Mongo-era release refuses.
    # The purge execs into the infra containers, so a machine that has none yet starts them first.
    _run(["mise", "exec", "--", "bash", "scripts/dev/docker-up.sh"], checkout)
    _tear_down(checkout)
    _run(
        ["mise", "exec", "--", "bash", "scripts/dev/sim-stack.sh", "up", "--no-web", "--no-seed"],
        checkout,
        BOOT_ENV,
    )
    return _api_url(checkout)


def _tear_down(checkout: Path) -> None:
    _run(["mise", "exec", "--", "bash", "scripts/dev/sim-stack.sh", "down", "--purge"], checkout)


def compare(
    baseline_url: str, candidate_url: str
) -> tuple[list[dict[str, JsonValue]], list[Difference]]:
    """Run the scenario on both stacks step by step; return the per-step record and every difference."""
    started = datetime.now(UTC)
    email = f"delivered+differential-{started:%Y%m%d%H%M%S}@resend.dev"
    baseline = StackDriver("baseline", baseline_url, email, started)
    candidate = StackDriver("candidate", candidate_url, email, started)
    baseline.mint_user()
    candidate.mint_user()
    record: list[dict[str, JsonValue]] = []
    found: list[Difference] = []
    for step in scenario():
        left, right = baseline.run(step), candidate.run(step)
        step_differences = differences(step, left, right)
        found += step_differences
        record.append(
            {
                "step": step.name,
                "request": f"{step.method} {API_PREFIX}{step.path}",
                "status": [left.status, right.status],
                "differences": [
                    {
                        "path": d.path,
                        "baseline": d.baseline,
                        "candidate": d.candidate,
                        "accepted": ACCEPTED_CHANGES.get(d.key()),
                    }
                    for d in step_differences
                ],
            }
        )
        marker = "=" if not step_differences else f"{len(step_differences)} diff"
        print(f"  {step.name:<36} {left.status} {right.status}  {marker}", flush=True)
    return record, found


def _summarise(record: list[dict[str, JsonValue]], found: list[Difference], report: Path) -> int:
    unexplained = [d for d in found if d.key() not in ACCEPTED_CHANGES]
    stale = sorted(set(ACCEPTED_CHANGES) - {d.key() for d in found})
    # A step both stacks fail the same way compares equal yet proves nothing about the surface.
    unexercised = [
        step
        for step in record
        if max(cast(list[int], step["status"])) >= httpx.codes.INTERNAL_SERVER_ERROR
    ]
    print(f"\n{len(found)} differences, {len(found) - len(unexplained)} accepted; report: {report}")
    for errored in unexercised:
        print(f"  UNEXERCISED {errored['step']}: answered {errored['status']}")
    for d in unexplained:
        print(
            f"  UNEXPLAINED {d.step} {d.path}: baseline={json.dumps(d.baseline)[:160]} candidate={json.dumps(d.candidate)[:160]}"
        )
    for step, path in stale:
        print(f"  STALE accepted change no longer seen: {step} {path}")
    return 1 if unexplained or stale or unexercised else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Boot (or reuse) both stacks, compare them, tear down what was booted; exit 1 on an unexplained difference or a step that errored."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--baseline-ref", default="origin/master")
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINE_DIR)
    parser.add_argument(
        "--baseline-url", help="drive this running API instead of booting the baseline"
    )
    parser.add_argument(
        "--candidate-url", help="drive this running API instead of booting this checkout"
    )
    parser.add_argument(
        "--keep-up", action="store_true", help="leave the stacks this run booted running"
    )
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)

    booted: list[Path] = []
    device = None
    email_sink = ThreadingHTTPServer(("localhost", EMAIL_SINK_PORT), _EmailSink)
    threading.Thread(target=email_sink.serve_forever, daemon=True).start()
    try:
        baseline_url = args.baseline_url
        if baseline_url is None or args.candidate_url is None:
            device = _mount_scratch_volume()
        if baseline_url is None:
            _ensure_baseline_checkout(args.baseline_dir, args.baseline_ref)
            baseline_url = _boot(args.baseline_dir)
            booted.append(args.baseline_dir)
        candidate_url = args.candidate_url
        if candidate_url is None:
            candidate_url = _boot(REPO_ROOT)
            booted.append(REPO_ROOT)
        print(f"comparing baseline {baseline_url} with candidate {candidate_url}")
        record, found = compare(baseline_url, candidate_url)
    finally:
        email_sink.shutdown()
        if not args.keep_up:
            for checkout in booted:
                _tear_down(checkout)
            if device is not None:
                subprocess.run(["diskutil", "eject", "force", device], check=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    # a dev harness, run by the operator on their own arguments
    args.report.write_text(json.dumps(record, indent=2, sort_keys=True))  # NOSONAR
    return _summarise(record, found, args.report)


if __name__ == "__main__":
    sys.exit(main())
