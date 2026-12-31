"""Drive each analytics journey through the real routes of a local sim-mode stack.

Every request is the one a client makes: the browser's routes with its PostHog
session header, Dodo's webhook signed with the real secret, and the bot path
through gaia-sim, which runs the shared bot pipeline against the bot API route.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import time
from typing import cast
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from pydantic import TypeAdapter
from standardwebhooks.webhooks import Webhook

from app.api.v1.middleware.client_type import CLIENT_TYPE_HEADER
from app.constants.analytics import POSTHOG_SESSION_HEADER
from app.constants.briefing import BriefChannel, DailyBriefDays
from app.constants.mascot import MascotEyeStyle, MascotHeadwear, MascotSkin
from app.constants.workflows import WorkflowDelivery
from app.models.brief_settings_models import (
    BriefingScheduleUpdate,
    DailyBriefSettings,
    WeeklyBriefSettings,
)
from app.models.conversation_send_models import (
    ConversationEvent,
    MessageAccepted,
    SendMessageRequest,
)
from app.models.device_token_models import (
    PlatformType,
    PushTokenRequest,
    PushUnregisterRequest,
)
from app.models.mascot_models import Mascot
from app.models.payment_models import PlanResponse, PlanTier
from app.models.user_models import (
    OnboardingAnswers,
    OnboardingNeed,
    OnboardingRequest,
)
from app.models.workflow_execution_models import WorkflowExecutionsResponse
from app.models.workflow_models import (
    CreateWorkflowRequest,
    TriggerConfig,
    TriggerType,
    WorkflowStep,
)
from app.schemas.hil_schemas import ApprovalDecisionRequest, UpdateHILPreferencesRequest
from scripts.evals.core.live_chat import TurnReader
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import EntrySurface
from shared.py.analytics.catalog.onboarding import HeardFrom, OnboardingStep
from shared.py.conversation_wire import ReplyOutcome

from .dodo_webhook import DODO_WEBHOOK_PATH, dodo_payment_events, signed_dodo_webhook
from .posthog_api import REPO_ROOT

DEV_USERS_PATH = "/dev/users"
PLANS_PATH = "/payments/plans"
PLANS = TypeAdapter(list[PlanResponse])


DEV_USER_HEADER = "X-Dev-User"
BOT_PLATFORM = "telegram"
WEBHOOK_SECRET_ENV = "DODO_WEBHOOK_PAYMENTS_SECRET"
SSE_DATA_PREFIX = "data: "
HTTP_TIMEOUT_S = 120.0
# The sim reply settles in seconds; past this the step is stuck.
REPLY_TIMEOUT_S = 120.0
BOT_SIM_TIMEOUT_S = 300
SIM_SAID = "analytics e2e"
SIM_REPLY = f"[[say:{SIM_SAID}]]"
# The ARQ worker runs a manual workflow; a sim run finishes in seconds.
WORKFLOW_RUN_TIMEOUT_S = 120.0
WORKFLOW_POLL_INTERVAL_S = 1.0
# The log shows a card a moment before its ledger row lands (ask_on_ledger); until then a
# decision reads 410, as an expired one does.
APPROVAL_ROW_TIMEOUT_S = 5.0
EXECUTION_RUNNING = "running"
EXECUTION_SUCCEEDED = "success"
# A schedule other than the default, so the PUT is a real change.
BRIEFING_SCHEDULE = BriefingScheduleUpdate(
    daily=DailyBriefSettings(
        enabled=True,
        days=DailyBriefDays.WEEKDAYS,
        hour=7,
        channels=[BriefChannel.EMAIL, BriefChannel.CHAT],
    ),
    weekly=WeeklyBriefSettings(enabled=True, channels=[BriefChannel.EMAIL]),
)
BRIEFING_SCHEDULE_PATH = "/briefings/schedule"
PHONE = PushTokenRequest(
    token="ExponentPushToken[analytics-e2e]", platform=PlatformType.IOS, device_id="analytics-e2e"
)

OWN_GAIA = Mascot(name="Moss", skin=MascotSkin.MINT, eye_style=MascotEyeStyle.SMOOTH)
DRESSED_GAIA = OWN_GAIA.model_copy(update={"headwear": MascotHeadwear.BERET})


class JourneyError(RuntimeError):
    """A journey's request did not get the response a working stack gives."""


@dataclass
class Stack:
    """The running local API, as one fresh dev user with one browser session."""

    api_url: str
    email: str
    session_id: str = field(default_factory=lambda: str(uuid4()))
    user_id: UserId | None = None

    def client(self) -> httpx.Client:
        """Return a client for the API's v1 routes, authenticated as this run's user."""
        return httpx.Client(
            base_url=f"{self.api_url}/api/v1",
            headers={DEV_USER_HEADER: self.email},
            timeout=HTTP_TIMEOUT_S,
        )

    def root(self) -> httpx.Client:
        """Return a client for the API's root routes as an outside app calls them: no user, no browser session."""
        return httpx.Client(base_url=self.api_url, timeout=HTTP_TIMEOUT_S)

    def browser(self) -> dict[str, str]:
        """Return the headers the web app adds to every request: its PostHog session."""
        return {POSTHOG_SESSION_HEADER: self.session_id}

    def owner(self) -> UserId:
        """Return the minted user's id."""
        if self.user_id is None:
            raise JourneyError("the dev user has not been minted")
        return self.user_id


def _expect(response: httpx.Response, status: HTTPStatus) -> httpx.Response:
    if response.status_code != status:
        raise JourneyError(
            f"{response.request.method} {response.request.url.path}: expected {status.value}, "
            f"got {response.status_code} {response.text[:300]}"
        )
    return response


def mint(stack: Stack) -> None:
    """Delete any user left by an earlier run, then mint a fresh one through the real signup path."""
    with stack.client() as api:
        deleted = api.delete(f"/dev/users/{stack.email}")
        if deleted.status_code not in (HTTPStatus.OK, HTTPStatus.NOT_FOUND):
            _expect(deleted, HTTPStatus.OK)
        minted = _expect(api.post(DEV_USERS_PATH, json={"email": stack.email}), HTTPStatus.OK)
    stack.user_id = UserId(str(minted.json()["id"]))


#: Every phase_completed the wizard walk below produces, in the order it reaches them.
ONBOARDING_PHASES = (
    OnboardingStep.QUESTIONS_ANSWERED,
    OnboardingStep.PAYWALL_REACHED,
    OnboardingStep.PAID_REVEAL_SEEN,
    OnboardingStep.FIRST_CHAT_OPENED,
)


#: The Q3 answer the walk gives; its questions_answered event must carry it.
ONBOARDING_HEARD_FROM = HeardFrom.REDDIT


def onboarding(stack: Stack) -> None:
    """Walk the wizard as the browser does, reporting the start twice as a reload would."""
    answers = OnboardingAnswers(
        profession="engineer", needs=[OnboardingNeed.INBOX], heard_from=ONBOARDING_HEARD_FROM
    )
    request = OnboardingRequest(**answers.model_dump(), timezone="UTC")
    with stack.client() as api:

        def report(step: OnboardingStep) -> None:
            _expect(
                api.post("/onboarding/phase", json={"phase": step.value}, headers=stack.browser()),
                HTTPStatus.OK,
            )

        report(OnboardingStep.STARTED)
        report(OnboardingStep.STARTED)
        _expect(
            api.put(
                "/onboarding/answers", json=answers.model_dump(mode="json"), headers=stack.browser()
            ),
            HTTPStatus.OK,
        )
        report(OnboardingStep.PAYWALL_REACHED)
        report(OnboardingStep.PAID_REVEAL_SEEN)
        _expect(
            api.post("/onboarding", json=request.model_dump(mode="json"), headers=stack.browser()),
            HTTPStatus.OK,
        )
        report(OnboardingStep.FIRST_CHAT_OPENED)


def _send(
    api: httpx.Client, stack: Stack, conversation_id: str, text: str = SIM_REPLY
) -> httpx.Response:
    """Send a scripted message into the conversation the way the web app does."""
    body = SendMessageRequest(message_id=str(uuid4()), text=text)
    return api.post(
        f"/conversations/{conversation_id}/messages",
        json=body.model_dump(mode="json", exclude_none=True),
        headers=stack.browser(),
    )


def paywall(stack: Stack) -> None:
    """Send a chat message as a free user, which the paywall refuses."""
    with stack.client() as api:
        _expect(_send(api, stack, str(uuid4())), HTTPStatus.PAYMENT_REQUIRED)


def account_deletion(stack: Stack) -> None:
    """Delete the account and take that back, before anything is paid or linked for it to end."""
    with stack.client() as api:
        _expect(
            api.post("/user/deletion", json={"confirm": "DELETE"}, headers=stack.browser()),
            HTTPStatus.OK,
        )
        _expect(api.delete("/user/deletion", headers=stack.browser()), HTTPStatus.NO_CONTENT)


def payment(stack: Stack) -> None:
    """Deliver a signed subscription.active and payment.succeeded for this user to the real route."""
    secret = os.environ.get(WEBHOOK_SECRET_ENV)
    if not secret:
        raise JourneyError(f"{WEBHOOK_SECRET_ENV} is not set; the API rejects unsigned webhooks")
    signer = Webhook(secret)
    with stack.client() as api:
        plans = PLANS.validate_json(_expect(api.get(PLANS_PATH), HTTPStatus.OK).content)
        product_id = next(
            (plan.dodo_product_id for plan in plans if plan.plan_type is PlanTier.PRO), None
        )
        if not product_id:
            raise JourneyError("No Pro plan is on sale; seed the catalogue with payment_setup.py")
        events = dodo_payment_events(stack.owner().distinct_id, stack.email, product_id)
        for kind, data in events:
            payload, headers = signed_dodo_webhook(signer, kind, data)
            _expect(api.post(DODO_WEBHOOK_PATH, content=payload, headers=headers), HTTPStatus.OK)


@contextmanager
def _events(
    api: httpx.Client, stack: Stack, conversation_id: str, accepted: MessageAccepted
) -> Generator[Iterator[str]]:
    """Open the conversation's events stream from the accepted message, as the browser does."""
    with api.stream(
        "GET",
        f"/conversations/{conversation_id}/events",
        params={"after": accepted.seq - 1},
        headers=stack.browser(),
    ) as events:
        if events.status_code != HTTPStatus.OK:
            events.read()
            _expect(events, HTTPStatus.OK)
        yield events.iter_lines()


def chat(stack: Stack) -> None:
    """Send one scripted message, follow the conversation's events until its reply settles, then press Stop."""
    conversation_id = str(uuid4())
    with stack.client() as api:
        sent = _expect(_send(api, stack, conversation_id), HTTPStatus.ACCEPTED)
        accepted = MessageAccepted.model_validate(sent.json())
        with _events(api, stack, conversation_id, accepted) as lines:
            await_reply(lines, accepted.message_id, deadline=time.monotonic() + REPLY_TIMEOUT_S)
        _expect(
            api.post(f"/conversations/{conversation_id}/stop", headers=stack.browser()),
            HTTPStatus.OK,
        )


def read_until(
    lines: Iterable[str], reader: TurnReader, until: Callable[[], bool], *, deadline: float
) -> None:
    """Feed the events stream to reader until until() holds."""
    for line in lines:
        if time.monotonic() > deadline:
            raise JourneyError(f"the conversation did not get there in time ({reader.progress()})")
        if not line.startswith(SSE_DATA_PREFIX):
            continue
        reader.feed(ConversationEvent.model_validate_json(line.removeprefix(SSE_DATA_PREFIX)).frame)
        if until():
            return
    raise JourneyError("the events stream ended before the conversation got there")


def await_reply(lines: Iterable[str], message_id: str, *, deadline: float) -> None:
    """Read the events stream until the reply answering message_id settles answered."""
    reader = TurnReader("", message_id, wait_for_work=False)
    read_until(lines, reader, lambda: reader.answered, deadline=deadline)
    outcome = reader.turn().outcome
    if outcome is not ReplyOutcome.ANSWERED:
        settled = outcome.value if outcome else "without a reply"
        raise JourneyError(f"the reply to {message_id} settled {settled}")


#: The program the sim stub's Responses route writes for the brief: grounded in its figures.
ARTIFACT_PROGRAM = (
    'root = Artifact("Analytics e2e launch", "Week one", [], [callout1])\n'
    'callout1 = Callout("good", "Sign-ups beat the target", '
    '"Sign-ups reached 1,840 against a target of 1,500.")'
)
#: A brief create_artifact's model turns into a small grounded dashboard, scripting its reply.
ARTIFACT_BRIEF = (
    "Sign-ups 1,840 in seven days against a target of 1,500. Daily sign-ups Tue to Mon: "
    f"310, 420, 270, 230, 210, 190, 210. Paid: 96. [[say:{ARTIFACT_PROGRAM}]]"
)
#: Someone other than the owner opening the shared link: the owner's own opens never count.
ARTIFACT_READER = "delivered+analytics-e2e-reader@resend.dev"
ARTIFACT_ID_PATTERN = re.compile(r'"artifact_id":\s*"([0-9a-f]{24})"')
#: The executor runs after comms replies; its card lands on the conversation.
ARTIFACT_TIMEOUT_S = 180.0


def _await_artifact_id(api: httpx.Client, conversation_id: str) -> str:
    """Wait for the executor's artifact_done card on the conversation; return its artifact id."""
    deadline = time.monotonic() + ARTIFACT_TIMEOUT_S
    while True:
        conversation = _expect(api.get(f"/conversations/{conversation_id}"), HTTPStatus.OK)
        found = ARTIFACT_ID_PATTERN.search(conversation.text)
        if found is not None:
            return cast("str", found.group(1))
        if time.monotonic() >= deadline:
            raise JourneyError(
                f"no stored artifact on {conversation_id} after {ARTIFACT_TIMEOUT_S:.0f}s"
            )
        time.sleep(WORKFLOW_POLL_INTERVAL_S)


def artifact(stack: Stack) -> None:
    """Create an artifact in chat, open it in the viewer and through its link, export its PDF."""
    tool = json.dumps(
        {"kind": "dashboard", "title": "Analytics e2e launch", "brief": ARTIFACT_BRIEF}
    )
    conversation_id = str(uuid4())
    with stack.client() as api:
        _expect(
            _send(api, stack, conversation_id, f"[[tool:create_artifact {tool}]] [[say:Done.]]"),
            HTTPStatus.ACCEPTED,
        )
        artifact_id = _await_artifact_id(api, conversation_id)
        _expect(
            api.get(f"/artifacts/{artifact_id}", headers=stack.browser()),
            HTTPStatus.OK,
        )
        state = _expect(
            api.post(
                "/l/state",
                json={"target": {"type": "openui_artifact", "id": artifact_id}},
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        )
        link = state.json()["link"]
        if not link:
            raise JourneyError("create_artifact left the artifact without a link")
        slug = link["slug"]
        # GAIA attaches a link that opens for the owner alone; sharing it widens it.
        _expect(
            api.patch(f"/l/{slug}", json={"access": "unlisted"}, headers=stack.browser()),
            HTTPStatus.OK,
        )
        _expect(api.get(f"/l/{slug}"), HTTPStatus.OK)
        # the page's open beacon, from a reader who is not the owner
        _expect(api.post(DEV_USERS_PATH, json={"email": ARTIFACT_READER}), HTTPStatus.OK)
        _expect(
            api.post(f"/l/{slug}/opened", headers={DEV_USER_HEADER: ARTIFACT_READER}),
            HTTPStatus.OK,
        )
        _expect(api.get(f"/l/{slug}/pdf"), HTTPStatus.OK)


#: A chat-preview bot's user agent: its fetch builds an unfurl and never counts as an open.
SLACKBOT_USER_AGENT = "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)"
#: A signed-in viewer other than the shared todo's owner.
LINK_STRANGER = "delivered+analytics-e2e-stranger@resend.dev"


def link_share(stack: Stack) -> None:
    """Share a todo, open it as a bot, a reader twice and a stranger, then narrow, rotate and revoke it."""
    with stack.client() as api:
        todo = _expect(
            api.post(
                "/todos", json={"title": "Analytics e2e shared todo"}, headers=stack.browser()
            ),
            HTTPStatus.CREATED,
        ).json()
        target = {"target": {"type": "todo_deliverable", "id": todo["id"]}}
        link = _expect(api.post("/l", json=target, headers=stack.browser()), HTTPStatus.OK).json()
        slug = link["slug"]
        _expect(api.post(DEV_USERS_PATH, json={"email": ARTIFACT_READER}), HTTPStatus.OK)
        _expect(api.post(DEV_USERS_PATH, json={"email": LINK_STRANGER}), HTTPStatus.OK)
        _expect(
            api.post(
                f"/l/{slug}/opened",
                headers={DEV_USER_HEADER: ARTIFACT_READER, "User-Agent": SLACKBOT_USER_AGENT},
            ),
            HTTPStatus.OK,
        )
        for _ in range(2):
            _expect(
                api.post(f"/l/{slug}/opened", headers={DEV_USER_HEADER: ARTIFACT_READER}),
                HTTPStatus.OK,
            )
        _expect(
            api.patch(
                f"/l/{slug}",
                json={"access": "owner"},
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        )
        # A denial counts only from the browser's /opened, never from a server-side read.
        _expect(
            api.post(f"/l/{slug}/opened", headers={DEV_USER_HEADER: LINK_STRANGER}),
            HTTPStatus.FORBIDDEN,
        )
        rotated = _expect(
            api.post(f"/l/{slug}/rotate", headers=stack.browser()), HTTPStatus.OK
        ).json()
        _expect(
            api.get(f"/l/{rotated['slug']}", headers=stack.browser()),
            HTTPStatus.OK,
        )
        _expect(api.post("/l/unshare", json=target, headers=stack.browser()), HTTPStatus.OK)


def briefing_schedule(stack: Stack) -> None:
    """Change the briefing schedule from settings, as the browser does."""
    with stack.client() as api:
        _expect(
            api.put(
                BRIEFING_SCHEDULE_PATH,
                json=BRIEFING_SCHEDULE.model_dump(mode="json"),
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        )


def own_gaia(stack: Stack) -> None:
    """Pick a GAIA on the phone and then dress it, before any plan is paid for."""
    with stack.client() as api:
        for mascot in (OWN_GAIA, DRESSED_GAIA):
            _expect(
                api.put(
                    "/user/mascot",
                    json=mascot.model_dump(mode="json"),
                    headers={CLIENT_TYPE_HEADER: EntrySurface.MOBILE.value},
                ),
                HTTPStatus.OK,
            )


def email_choices(stack: Stack) -> None:
    """Turn tips and check-ins off in settings, as the browser does."""
    with stack.client() as api:
        _expect(
            api.put(
                "/notifications/preferences/email-topics",
                json={"tips": False},
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        )


def phone_notifications(stack: Stack) -> None:
    """Turn a phone's notifications on, open the app again, then turn them off."""
    off = PushUnregisterRequest(device_id=PHONE.device_id)
    with stack.client() as api:
        for path, body in (
            ("register", PHONE),
            ("register", PHONE),
            ("unregister", off),
        ):
            _expect(
                api.post(
                    f"/notifications/{path}-device",
                    json=body.model_dump(mode="json"),
                    headers={CLIENT_TYPE_HEADER: EntrySurface.MOBILE.value},
                ),
                HTTPStatus.NO_CONTENT,
            )


def briefs_off_guard(stack: Stack) -> None:
    """Turn briefs off with a workflow on the brief: refused, then done once it moves to now."""
    request = CreateWorkflowRequest(
        title="analytics e2e brief",
        prompt=SIM_REPLY,
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
        steps=[WorkflowStep(title="reply", description=SIM_REPLY)],
        generate_immediately=False,
        delivery=WorkflowDelivery.BRIEF,
    )
    off = BriefingScheduleUpdate(
        daily=BRIEFING_SCHEDULE.daily.model_copy(update={"enabled": False}),
        weekly=BRIEFING_SCHEDULE.weekly.model_copy(update={"enabled": False}),
    )
    with stack.client() as api:
        created = _expect(
            api.post("/workflows", json=request.model_dump(mode="json"), headers=stack.browser()),
            HTTPStatus.OK,
        )
        workflow_id = created.json()["workflow"]["id"]
        _expect(
            api.put(
                BRIEFING_SCHEDULE_PATH, json=off.model_dump(mode="json"), headers=stack.browser()
            ),
            HTTPStatus.CONFLICT,
        )
        moved = off.model_copy(update={"workflow_deliveries": {workflow_id: WorkflowDelivery.NOW}})
        _expect(
            api.put(
                BRIEFING_SCHEDULE_PATH, json=moved.model_dump(mode="json"), headers=stack.browser()
            ),
            HTTPStatus.OK,
        )


def workflow(stack: Stack) -> None:
    """Create a manual workflow, then run it."""
    request = CreateWorkflowRequest(
        title="analytics e2e",
        prompt=SIM_REPLY,
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
        steps=[WorkflowStep(title="reply", description=SIM_REPLY)],
        generate_immediately=False,
        delivery=WorkflowDelivery.NOW,
    )
    with stack.client() as api:
        created = _expect(
            api.post("/workflows", json=request.model_dump(mode="json"), headers=stack.browser()),
            HTTPStatus.OK,
        )
        workflow_id = created.json()["workflow"]["id"]
        _expect(
            api.post(f"/workflows/{workflow_id}/execute", json={}, headers=stack.browser()),
            HTTPStatus.OK,
        )
        await_execution(api, workflow_id)


#: The gated call the approval journey makes: it asks once the user sets it to always ask.
APPROVAL_TOOL = "create_todo"
APPROVAL_TODO_TITLE = "Analytics e2e approved todo"
#: Asks before every todo GAIA adds and nothing else, as a user sets it in settings.
ASK_BEFORE_TODOS = UpdateHILPreferencesRequest(
    mode="always_allow", tool_overrides={APPROVAL_TOOL: True}, never_auto_tools=[]
)


def approval_card(stack: Stack) -> None:
    """Set todos to always ask, have GAIA add one, and approve its card once the turn waits on it."""
    tool = json.dumps({"title": APPROVAL_TODO_TITLE})
    conversation_id = str(uuid4())
    with stack.client() as api:
        _expect(
            api.put(
                "/approvals/preferences",
                json=ASK_BEFORE_TODOS.model_dump(mode="json"),
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        )
        text = f"[[tool:{APPROVAL_TOOL} {tool}]] [[say:Added.]]"
        sent = _expect(_send(api, stack, conversation_id, text), HTTPStatus.ACCEPTED)
        accepted = MessageAccepted.model_validate(sent.json())
        reader = TurnReader(text, accepted.message_id)
        with _events(api, stack, conversation_id, accepted) as lines:
            deadline = time.monotonic() + REPLY_TIMEOUT_S
            # Decided only once the turn has answered, so no reply races the decision.
            read_until(
                lines,
                reader,
                lambda: reader.answered and reader.awaiting_approval,
                deadline=deadline,
            )
            [approval_id] = {seen.approval_id for seen in reader.turn().approvals}
            _expect(_decide(api, stack, approval_id), HTTPStatus.OK)
            # Settled: the approved call ran and its write-up landed.
            read_until(lines, reader, lambda: reader.settled, deadline=deadline)


def _decide(api: httpx.Client, stack: Stack, approval_id: str) -> httpx.Response:
    """Approve a card as the browser does, once its ledger row has landed."""
    deadline = time.monotonic() + APPROVAL_ROW_TIMEOUT_S
    while True:
        decided = api.post(
            f"/approvals/{approval_id}/decision",
            json=ApprovalDecisionRequest(decision="approve").model_dump(mode="json"),
            headers=stack.browser(),
        )
        if decided.status_code != HTTPStatus.GONE or time.monotonic() >= deadline:
            return decided
        time.sleep(WORKFLOW_POLL_INTERVAL_S)


def await_execution(
    api: httpx.Client,
    workflow_id: str,
    *,
    timeout_s: float = WORKFLOW_RUN_TIMEOUT_S,
    poll_s: float = WORKFLOW_POLL_INTERVAL_S,
) -> None:
    """Wait for the worker to finish the workflow's run; raise unless it succeeded."""
    deadline = time.monotonic() + timeout_s
    while True:
        executions = WorkflowExecutionsResponse.model_validate(
            _expect(api.get(f"/workflows/{workflow_id}/executions"), HTTPStatus.OK).json()
        ).executions
        finished = [run for run in executions if run.status != EXECUTION_RUNNING]
        if len(finished) > 1:
            raise JourneyError(
                f"workflow {workflow_id} executed once but has {len(finished)} finished runs"
            )
        if finished:
            [run] = finished
            if run.status != EXECUTION_SUCCEEDED:
                raise JourneyError(
                    f"workflow {workflow_id} run ended {run.status}: {run.error_message}"
                )
            return
        if time.monotonic() >= deadline:
            raise JourneyError(
                f"workflow {workflow_id} still {EXECUTION_RUNNING} after {timeout_s:.0f}s"
                if executions
                else f"workflow {workflow_id} never started in {timeout_s:.0f}s: no ARQ worker took it"
            )
        time.sleep(poll_s)


def bot(stack: Stack, transcript: Path) -> None:
    """Send one message through gaia-sim, the real shared bot pipeline, as a linked telegram user."""
    command = [
        "pnpm",
        "nx",
        "run",
        "bot-harness:sim",
        "--",
        "send",
        "--emulate",
        BOT_PLATFORM,
        "--user",
        stack.email,
        "--api",
        stack.api_url,
        "--out",
        str(transcript),
        SIM_REPLY,
    ]
    run_whole_tree(command, BOT_SIM_TIMEOUT_S)
    # A post the API failed still exits 0: the reply reaching the chat is the proof. A reply
    # streams as a send and its edits, so each bubble reads as its last text.
    bubbles: dict[str, str] = {}
    for event in map(json.loads, transcript.read_text(encoding="utf-8").splitlines()):
        if event["type"] in ("send", "edit"):
            bubbles[event["messageId"]] = event["text"]
    sent = list(bubbles.values())
    if SIM_SAID not in sent:
        raise JourneyError(f"gaia-sim never delivered the reply {SIM_SAID!r}; it sent {sent}")


def run_whole_tree(command: list[str], timeout_s: float) -> None:
    """Run command from the repo root; on a timeout, kill it and every process it started."""
    # Its own session, so a timeout stops nx's whole tree, not only nx: a stray sender kept
    # polling the API long after a run that timed out.
    with subprocess.Popen(
        command,
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as child:
        try:
            _, stderr = child.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
            raise JourneyError(f"{command[0]} did not finish in {timeout_s}s") from None
    if child.returncode != 0:
        raise JourneyError(f"{command[0]} exited {child.returncode}: {stderr[-1000:]}")


#: A public app the journey registers; its redirect URI only receives the code, nothing listens there.
CONNECTED_APP_REDIRECT_URI = "http://127.0.0.1:53682/callback"
CONNECTED_APP_SCOPES = "gaia:read gaia:write"


def _pkce() -> tuple[str, str]:
    """Return a PKCE verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _query_value(url: str, key: str) -> str:
    values = parse_qs(urlsplit(url).query).get(key)
    if not values:
        raise JourneyError(f"{key} missing from {url}")
    return values[0]


def _consent_request(root: httpx.Client, client_id: str, challenge: str) -> str:
    """Start an app's authorize request and return the consent request it parks."""
    response = _expect(
        root.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CONNECTED_APP_REDIRECT_URI,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": CONNECTED_APP_SCOPES,
                "state": "analytics-e2e",
            },
        ),
        HTTPStatus.FOUND,
    )
    return _query_value(response.headers["location"], "request")


def connected_app(stack: Stack) -> None:
    """Connect an outside app: decline it once, approve read and write, let it take tokens, narrow it, disconnect it."""
    with stack.root() as root, stack.client() as api:
        registration = {
            "client_name": "Analytics e2e app",
            "redirect_uris": [CONNECTED_APP_REDIRECT_URI],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": CONNECTED_APP_SCOPES,
        }
        client_id = _expect(root.post("/register", json=registration), HTTPStatus.CREATED).json()[
            "client_id"
        ]
        verifier, challenge = _pkce()
        declined = _consent_request(root, client_id, challenge)
        _expect(
            api.post(f"/connected-apps/consent/{declined}/decline", headers=stack.browser()),
            HTTPStatus.OK,
        )
        approved = _consent_request(root, client_id, challenge)
        redirect = _expect(
            api.post(
                "/connected-apps/approve",
                json={"request_id": approved, "access": "read_write"},
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        ).json()["redirect_url"]
        _expect(
            root.post(
                "/token",
                data={
                    "grant_type": "authorization_code",
                    "code": _query_value(redirect, "code"),
                    "redirect_uri": CONNECTED_APP_REDIRECT_URI,
                    "client_id": client_id,
                    "code_verifier": verifier,
                },
            ),
            HTTPStatus.OK,
        )
        grants = _expect(api.get("/connected-apps/grants", headers=stack.browser()), HTTPStatus.OK)
        grant_id = grants.json()["apps"][0]["grant_id"]
        _expect(
            api.patch(
                f"/connected-apps/grants/{grant_id}",
                json={"access": "read"},
                headers=stack.browser(),
            ),
            HTTPStatus.OK,
        )
        _expect(
            api.delete(f"/connected-apps/grants/{grant_id}", headers=stack.browser()),
            HTTPStatus.NO_CONTENT,
        )
