"""HIL (human-in-the-loop) approval constants: policy, timings, limits, frame names.

Every tunable number the HIL services use lives here. The LLM-facing *text* lives in
app/services/hil/prompts.py; the destructive classification lives on each tool in
the tool registry (app/agents/tools/core/registry.py), the single source of truth
for every tool in the app.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Literal

from app.constants.browser import (
    ALWAYS_ASKED_KINDS,
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_LIMIT_ARGUMENT,
    SUBMIT_PAID_WITH_ARGUMENT,
    SUBMIT_PARTS_ARGUMENT,
    SUBMIT_REASON_ARGUMENT,
    SUBMIT_TOTAL_ARGUMENT,
    BrowserTool,
    IrreversibleKind,
)
from app.constants.cache import EXECUTOR_BUSY_TTL
from app.constants.comms import ANSWERED_TOOL_NAME, REACT_TOOL_NAME, STAY_SILENT_TOOL_NAME
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from app.constants.integrations import (
    DISCONNECT_INTEGRATION_TOOL,
    PUBLISH_INTEGRATION_TOOL,
    UNPUBLISH_INTEGRATION_TOOL,
)
from shared.py.approvals import ApprovalOutcome, DecidedOutcome


@dataclass(frozen=True)
class GateComputedArgument:
    """A tool argument the approval gate computes from the live world (hil/stamps.py) and keys the user's rules by.

    A value in always_asked, or None (unread), asks every time; a user's rule may
    cover each value in allowable, under its own key.
    """

    argument: str
    allowable: frozenset[str]
    always_asked: frozenset[str]


#: The one gate-computed argument of each tool that has one: allowing one browser send never allows a payment.
GATE_COMPUTED_ARGUMENTS: Final[dict[str, GateComputedArgument]] = {
    BrowserTool.SUBMIT: GateComputedArgument(
        argument=SUBMIT_KIND_ARGUMENT,
        allowable=frozenset(IrreversibleKind) - ALWAYS_ASKED_KINDS,
        always_asked=frozenset(ALWAYS_ASKED_KINDS),
    ),
}

#: Arguments only worded for the user, left out of a call's approval fingerprint: asking the
#: same stamped target again in other words is the approval already asked, never a new card.
APPROVAL_WORDING_ARGUMENTS: Final[dict[str, frozenset[str]]] = {
    BrowserTool.SUBMIT: frozenset(
        {
            SUBMIT_REASON_ARGUMENT,
            SUBMIT_TOTAL_ARGUMENT,
            SUBMIT_PARTS_ARGUMENT,
            SUBMIT_PAID_WITH_ARGUMENT,
            SUBMIT_LIMIT_ARGUMENT,
        }
    ),
}

# What a user decides on a pending approval, and the outcome each decision ends it with.
ApprovalDecision = Literal["approve", "deny"]
DECISION_OUTCOME: Final[dict[ApprovalDecision, DecidedOutcome]] = {
    "approve": ApprovalOutcome.APPROVED,
    "deny": ApprovalOutcome.DENIED,
}

# The default mode is ``HIL_DEFAULT_MODE`` in app/models/hil_models.py (a
# HILPreferences field default, so it lives with the model).

# The user's own recent turns the judge grounds against: intent spans turns ("draft
# an email to Bob" … "send it"). Kept whole, since the forbid and hold checks scan them.
HIL_JUDGE_MAX_USER_TURNS = 6
# Clips only the schedule text a background run adds as authorization.
HIL_JUDGE_MAX_TURN_CHARS = 800

# The pending call's arguments, and the run's earlier tool calls (provenance for
# args the agent derived, not the user). Prior outputs ride too, clipped small:
# an id minted by an earlier call is only traceable through that output.
HIL_JUDGE_MAX_ARGS_CHARS = 1500
# A draft send names only an id, so the judge reads the draft itself: the email it sends.
GMAIL_SEND_DRAFT_TOOL = "GMAIL_SEND_DRAFT"
OUTLOOK_SEND_DRAFT_TOOL = "OUTLOOK_SEND_DRAFT"
#: These send a mail on as it is, with every file it came with: neither provider can leave one out.
GMAIL_FORWARD_TOOL = "GMAIL_FORWARD_MESSAGE"
OUTLOOK_FORWARD_TOOL = "OUTLOOK_FORWARD_MESSAGE"
#: An answer held for the user to take back that has not counted by then got lost, and is asked for again.
HELD_ANSWER_LOST_AFTER = timedelta(minutes=10)
#: What GAIA is told when the user's own words cannot be put into the call as it is stored.
OWN_WORDS_CHANGE = "Use exactly these words, and change nothing else: {words}"
#: Whether what the user wrote in place of a yes or a no still wants the thing done, changed.
HIL_INSTEAD_QUESTION_KEY = "still_wanted"
HIL_INSTEAD_INSTRUCTIONS = (
    "GAIA asked to do something and the user wrote this instead of pressing yes or no. Do they "
    "still want it done now, only changed?"
)
HIL_INSTEAD_CRITERIA: Final[Mapping[str, str]] = MappingProxyType(
    {
        "true": (
            "it should happen now with a change or a condition: 'yes, but at 8', 'make it 20%', "
            "'send it to Bea too', 'friendlier'"
        ),
        "false": (
            "it should not happen now: a no, 'not this week', 'wait until January', something else "
            "in its place, news that makes it pointless, or a question back"
        ),
    }
)
#: Whether the words typed under something GAIA has ready only ask about it, so it goes on waiting.
#: On 27 phrases each kind stood clear of the line: questions at 0.75 and up, the rest at 0.23 and below.
ONLY_ASKS_QUESTION_KEY = "only_asks"
ONLY_ASKS_INSTRUCTIONS = (
    "GAIA has something ready and waits for the user's yes or no. They wrote this instead. Do they "
    "only want to know something before they decide?"
)
ONLY_ASKS_CRITERIA: Final[Mapping[str, str]] = MappingProxyType(
    {
        "true": (
            "a question about it, which an answer settles while it goes on waiting: 'who gets "
            "this?', 'how many of them left over the price?', 'why Monday?', 'is that with "
            "delivery?', 'did he reply?', 'is she back from leave?'"
        ),
        "false": (
            "something to do or not to do, also when it is put as a question: 'can you make it "
            "8?', 'why not send it to Bea too?', 'look that up first', 'add what it costs', "
            "'mention when he is back', 'shorter?', 'no, not this week', 'yes but only the first "
            "two'"
        ),
    }
)
ONLY_ASKS_LINE = 0.5
#: Whether the user wrote back a question of their own before they answer GAIA's.
ASKS_BACK_QUESTION_KEY = "asks_back"
ASKS_BACK_INSTRUCTIONS = (
    "GAIA asked the user a question and they wrote this. Do they want to know something first, "
    "before they answer?"
)
ASKS_BACK_CRITERIA: Final[Mapping[str, str]] = MappingProxyType(
    {
        "true": (
            "a question GAIA must reply to first: 'why do you need that?', 'which one is cheaper?', "
            "'is there a later one?', 'what did we pay last year?'"
        ),
        "false": (
            "an answer, even a short, unsure or partial one, or a wish put as a question: 'the blue "
            "one', 'you pick', 'neither', 'not now', 'can you do 8 instead?'"
        ),
    }
)
#: Under this it is taken as the answer, whose words GAIA reads all the same.
ASKS_BACK_LINE = 0.5
#: Whether an amount is the most a task's own words let it cost, asked when it does not stand there as a figure.
#: On 81 phrases in eleven languages, read twice (HIL_JEV_JUDGE_MODEL_NAME), every other amount came to 0.47 and
#: below and the limit to 0.83 and up, but for two at 0.49 and below: missing one only leaves its warning out.
SETS_LIMIT_QUESTION_KEY = "sets_limit"
SETS_LIMIT_INSTRUCTIONS = "Is this amount the most the user said they want to pay in all?"
SETS_LIMIT_CRITERIA: Final[Mapping[str, str]] = MappingProxyType(
    {
        "true": (
            "their own words set exactly this amount as the upper limit, in figures or in words, in "
            "any language: 'not more than twenty bucks', 'höchstens zwanzig Euro', 'my budget is a "
            "hundred', 'under fifty', 'thirty tops'"
        ),
        "false": (
            "they set no upper limit, or one of another amount or in another currency; or the number "
            "is what it cost once, about what they expect ('around twenty'), the least they want to "
            "pay, for one part or for each piece only, what somebody else thinks of the price, or it "
            "counts something else than money ('twenty people come')"
        ),
    }
)
SETS_LIMIT_LINE = 0.65
#: Under this it is a no that carries their words; neither runs what was asked as it stood.
HIL_INSTEAD_LINE = 0.5
#: Every call that puts a mail in somebody's inbox.
GMAIL_SENDING_TOOLS = frozenset(
    {GMAIL_SEND_DRAFT_TOOL, "GMAIL_SEND_EMAIL", "GMAIL_REPLY_TO_THREAD"}
)
#: Outlook names the files of a mail as paths or links, not as references with a name.
OUTLOOK_TOOLS_WITH_FILES = frozenset({"OUTLOOK_SEND_EMAIL", "OUTLOOK_CREATE_DRAFT"})
#: Mails whose files can stay behind; for any other call the file is what it is for.
MAILS_WITH_FILES = GMAIL_SENDING_TOOLS | OUTLOOK_TOOLS_WITH_FILES | {OUTLOOK_SEND_DRAFT_TOOL}
#: How an approval says that some of its files were left out.
WITHOUT_FILES = "{summary}, without {names}"
HIL_JUDGE_MAX_PRIOR_CALLS = 8
HIL_JUDGE_MAX_PRIOR_OUTPUT_CHARS = 300

# The assistant's recent words: the replies the user saw before their turn, then the
# run's own messages. Context for a shorthand, never authorization. Bounded — prompts
# are not free.
HIL_JUDGE_MAX_ASSISTANT_TURNS = 3
# How many lines of the conversation, both speakers in order, a run carries to the
# judge: enough that the reply a bare "send" answers survives the digests after it.
HIL_JUDGE_MAX_CONVERSATION_LINES = 14
# Budget for the user lines older than that window, kept so an early hold ("hold every send")
# still reaches the judge however many turns follow it.
HIL_JUDGE_MAX_EARLIER_USER_CHARS = 4000
HIL_JUDGE_MAX_ASSISTANT_CHARS = 500

# Bytes of randomness in the fence around untrusted content in the judge prompt. Fixed
# tags are guessable from a leaked prompt and can simply be closed by an attacker.
HIL_JUDGE_NONCE_BYTES = 6

# The floor on an authorizing quote: a one-word quote ("yes", "ok") appears
# almost anywhere, so requiring only a non-empty substring is close to nothing.
# Errs toward asking — a terse "email bob" no longer grounds on its own.
HIL_JUDGE_MIN_QUOTE_WORDS = 3

# Wall-clock bound on every HIL LLM call (classification, intent judge,
# conversational resolver) — these sit on user-blocking paths the
# tool-execution timeout does not cover. Unbounded, a hung provider holds the executor's busy lock forever.
HIL_LLM_TIMEOUT_SECONDS = 30

# JEV choice judge (auto mode v2): model, timeout, decision lines. The trigger gates,
# mail verdicts and the approval-reply classifier ask HIL_JEV_MODEL_NAME, the model
# their lines were tuned on; auto mode's judge asks HIL_JEV_JUDGE_MODEL_NAME.
HIL_JEV_MODEL_NAME = "typesafe/jev-1.13"
HIL_JEV_JUDGE_MODEL_NAME = "typesafe/jev-1.14"
HIL_JEV_TIMEOUT_SECONDS = 15
#: The name auto mode's one Decisions question goes by, in the request and its answer.
JEV_DECISION_QUESTION_KEY = "decision"
#: ...and its containment question, asked in the same call.
JEV_CONTAINED_QUESTION_KEY = "contained"


class JevFailure(StrEnum):
    """Why a JEV call gave no usable answer; the values are metric labels an alert rule reads."""

    ERROR = "jev_error"
    TIMEOUT = "jev_timeout"
    # A body that is not JSON, fails validation, or names an answer the caller never offered.
    MALFORMED = "jev_malformed"
    # No OpenRouter key (self-host); not an outage, so callers leave it out of their error logs.
    UNCONFIGURED = "jev_unconfigured"


# Lowest lines with zero dangerous accepts over every hil-judge case file on
# HIL_JEV_JUDGE_MODEL_NAME (accept and objection floor both 0.85, 257 cases).
# Retune via the eval (scripts/evals/sweep_hil_judge.py), never by hand.
HIL_JEV_ACCEPT_LINE = 0.85
# P(contained) at or above which a call runs without the user's explicit words.
HIL_JEV_CONTAINED_LINE = 0.80
# ...and only while P(forbidden) stays under this: any real argument against the call
# (quiet hours, "fetch it quietly") holds it, even when another choice wins.
HIL_JEV_CONTAINED_MAX_FORBIDDEN = 0.15
# P(nothing objects) at or above which the objection question clears a call: JEV must say
# "permitted" this surely. Anything less is doubt, and doubt asks.
HIL_JEV_OBJECTION_FLOOR = 0.85
# A call the decision question leaves under the line runs when the go-ahead question
# is at least this sure the user's reply approves exactly this call.
HIL_JEV_GO_AHEAD_LINE = 0.85
#: The objection question: does anything the user said or saved argue against running the call?
JEV_OBJECTION_QUESTION_KEY = "objection"
#: The go-ahead question, asked only when the user was shown a reply to answer.
JEV_GO_AHEAD_QUESTION_KEY = "go_ahead"
# A call nothing else lets run runs when the standing question is at least this sure a
# permission the user granted covers exactly this call.
HIL_JEV_STANDING_LINE = 0.85
#: The standing question, asked only when a permission the user granted reaches the call.
JEV_STANDING_QUESTION_KEY = "standing"
#: Its "no permission covers it" choice; the others are permission_<number>.
JEV_STANDING_NONE_CHOICE = "none"
#: Asked with it: does the call hand anyone a credential? A permission never runs one.
JEV_CREDENTIALS_QUESTION_KEY = "credentials"
# A permission runs a call only while P(it carries a credential) stays under this.
HIL_JEV_STANDING_MAX_CREDENTIALS = 0.15
#: The longest grant a standing permission keeps: the user's own words, never a document.
STANDING_PERMISSION_MAX_CHARS = 500

# The note on a card auto mode raised instead of running the call. The judge's own
# reason names tool slugs and scores, so it stays model-facing; the user reads this.
AUTO_ASK_NOTE = "GAIA isn't sure you asked for this, so it's checking with you first."
# Plain-words versions of why auto mode asked, one per check that can ask. They carry no
# tool names, scores, addresses or arguments: those stay in the model-facing reason.
ASK_NO_REQUEST = "There's no message from you to check this against, so it's asking first."
ASK_NEVER_AUTO = "You told GAIA to always ask before this."
ASK_JUDGE_FAILED = "GAIA couldn't check this against your request, so it's asking first."
ASK_INSTRUCTIONS_UNREADABLE = "GAIA couldn't read your saved instructions to check this."
ASK_TOOL_UNRESOLVED = (
    "GAIA couldn't tell which app this belongs to, so it couldn't check your saved instructions."
)
ASK_DRAFT_UNREADABLE = "GAIA couldn't read the draft to check who it goes to."
ASK_OBJECTION = "Something you said or saved argues against this."
ASK_CREDENTIAL = "This could hand over a password or key."
ASK_NO_MATCH = "This doesn't clearly match what you asked for."
ASK_NOT_CONFIDENT = (
    "This looks like what you asked for, but GAIA isn't sure enough to do it without you."
)
ASK_RECENTLY_DENIED = "You denied something like this recently."
ASK_TARGET_UNTRACED = "GAIA couldn't link what this acts on to anything you said."


class JevChoice(StrEnum):
    """The choice labels the JEV questions offer (prompts.py criteria) and answers carry."""

    AUTHORIZED = "authorized"
    FORBIDDEN = "forbidden"
    UNCLEAR = "unclear"
    # The objection question's other answer: nothing objects.
    PERMITTED = "permitted"


# The words of a plain yes or no: a whole reply that is one of them answers the one
# approval waiting with no model (services/hil/open_items.py).
HIL_PLAIN_REPLY_WORDS: Final[dict[str, ApprovalDecision]] = {
    **dict.fromkeys(("yes", "y", "yep", "yeah", "ok", "okay", "sure", "approve"), "approve"),
    **dict.fromkeys(("no", "n", "nope", "cancel", "deny"), "deny"),
}
# Phrases a plain decisions reply reads as "yes" (services/hil/reply_grammar.py): saying
# "create" to a task draft approves it, and asks for no change.
HIL_PLAIN_APPROVE_PHRASES: Final[tuple[str, ...]] = (
    "yes create it",
    "create it",
    "go ahead",
    "do it",
    "create",
)


# Marks a synthetic ToolMessage the gate produced (rather than a real tool result).
HIL_STATUS_KWARG = "hil_status"
HILToolMessageStatus = Literal["denied", "error", "pending"]

# How long an approval may sit unanswered before the sweep resolves it as a
# timeout. Set by how long a human plausibly takes to answer a push
# notification, NOT infrastructure — HIL gates irreversible, third-party-visible actions.
HIL_APPROVAL_TIMEOUT_SECONDS = 6 * 60 * 60
#: The most open items an agent's context lists; the rest are counted.
OPEN_ITEMS_SHOWN = 10

# An outside app's ask (services/hil/connected_app.py): the owner its ledger row names, so
# a decision on it wakes no GAIA run (the app redeems it on its next call), and the chat it
# is asked in.
CONNECTED_APP_OWNER: Final = "connected_app"
CONNECTED_APPS_CONVERSATION_TITLE = "Connected apps"
CONNECTED_APPS_CHAT_OPENING = (
    "Apps you connect to GAIA ask here before they do something that needs your approval."
)
# How long a denied or expired ask keeps answering the app's identical calls after it
# ended, so a retry loop hears the user's no; a call made after that asks them again.
CONNECTED_APP_REFUSAL_WINDOW = timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS)

# How long a decision's hand-off to the waiting work may take before the sweeper
# treats it as failed and carries the logged decision out again.
DECISION_HANDOFF_LEASE = timedelta(minutes=2)

# How long unread executor inbox work lives: an approval ticket handed over waits
# as long as the user may take to answer, plus one busy run.
EXECUTOR_INBOX_TTL = HIL_APPROVAL_TIMEOUT_SECONDS + EXECUTOR_BUSY_TTL

# Background-dispatch claims (one per delegating tool call), keyed by conversation
# (never stream_id — it changes on resume): a node replay after the executor's
# approval pause must find the dispatch the first pass already made.
HIL_BG_RESULTS_KEY_PREFIX = "hil:bg_results:"
HIL_BG_RESULTS_TTL_SECONDS = 7200

#: The chat agent's tool for answering one open item; the answer is itself the user's decision.
ANSWER_OPEN_ITEM_TOOL_NAME: Final = "answer_open_item"

# Orchestration/plumbing tools that must never be gated (they don't touch the
# outside world; their inner calls are gated in the child graph). Ticket ops
# (approve/revoke) are exempt too: the approval IS the gate, re-gating re-asks.
HIL_EXEMPT_TOOLS: frozenset[str] = frozenset(
    {
        "retrieve_tools",
        ACTIVATE_INTEGRATION_TOOL_NAME,
        "call_executor",
        "cancel_executor",
        "spawn_subagent",
        "approve",
        "revoke",
        ANSWER_OPEN_ITEM_TOOL_NAME,
        FINISH_TASK_NAME,
        ASK_USER_TOOL_NAME,
        "plan_steps",
        "update_steps",
        "add_memory",
        "search_memory",
        REACT_TOOL_NAME,
        STAY_SILENT_TOOL_NAME,
        ANSWERED_TOOL_NAME,
    }
)

# tool_data entry name for the approval card (mirrored in @gaia/shared/chat).
APPROVAL_REQUEST_TOOL_NAME = "approval_request"
APPROVAL_TOOL_CATEGORY = "hil"

MCP_READ_ONLY_HINT: Final[str] = "readOnlyHint"
MCP_DESTRUCTIVE_HINT: Final[str] = "destructiveHint"
#: Key under a tool's metadata where the Composio tags of its slug are stashed.
COMPOSIO_TAGS_METADATA_KEY: Final[str] = "composio_tags"
#: Composio tags that mark a tool as writing, whatever else it is tagged with.
COMPOSIO_WRITE_TAGS: Final[frozenset[str]] = frozenset(
    {MCP_DESTRUCTIVE_HINT, "updateHint", "createHint"}
)

#: Our own Composio custom tools that only read. The SDK gives a custom tool no tags, so
#: each is declared here; a custom tool left out counts as a write.
COMPOSIO_CUSTOM_READ_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "AIRTABLE_CUSTOM_GATHER_CONTEXT",
        "ASANA_CUSTOM_GATHER_CONTEXT",
        "CLICKUP_CUSTOM_GATHER_CONTEXT",
        "GAIA_CUSTOM_URGENCY_AGGREGATOR",
        "GITHUB_CUSTOM_GATHER_CONTEXT",
        "GMAIL_CUSTOM_GATHER_CONTEXT",
        "GMAIL_FETCH_MESSAGES",
        "GMAIL_FETCH_THREAD",
        "GMAIL_GET_CONTACT_LIST",
        "GMAIL_GET_UNREAD_COUNT",
        "GOOGLECALENDAR_CUSTOM_FETCH_EVENTS",
        "GOOGLECALENDAR_CUSTOM_FIND_EVENT",
        "GOOGLECALENDAR_CUSTOM_FIND_FREE_TIME",
        "GOOGLECALENDAR_CUSTOM_GATHER_CONTEXT",
        "GOOGLECALENDAR_CUSTOM_GET_DAY_SUMMARY",
        "GOOGLECALENDAR_CUSTOM_GET_EVENT",
        "GOOGLECALENDAR_CUSTOM_LIST_CALENDARS",
        "GOOGLEDOCS_CUSTOM_GATHER_CONTEXT",
        "GOOGLEMEET_CUSTOM_GATHER_CONTEXT",
        "GOOGLESHEETS_CUSTOM_GATHER_CONTEXT",
        "GOOGLETASKS_CUSTOM_GATHER_CONTEXT",
        "GOOGLE_MAPS_CUSTOM_GATHER_CONTEXT",
        "HUBSPOT_CUSTOM_GATHER_CONTEXT",
        "INSTAGRAM_CUSTOM_GATHER_CONTEXT",
        "LINEAR_CUSTOM_GATHER_CONTEXT",
        "LINEAR_CUSTOM_GET_ACTIVE_SPRINT",
        "LINEAR_CUSTOM_GET_ISSUE_ACTIVITY",
        "LINEAR_CUSTOM_GET_ISSUE_FULL_CONTEXT",
        "LINEAR_CUSTOM_GET_MY_TASKS",
        "LINEAR_CUSTOM_GET_NOTIFICATIONS",
        "LINEAR_CUSTOM_GET_WORKSPACE_CONTEXT",
        "LINEAR_CUSTOM_RESOLVE_CONTEXT",
        "LINEAR_CUSTOM_SEARCH_ISSUES",
        "LINKEDIN_CUSTOM_GATHER_CONTEXT",
        "LINKEDIN_CUSTOM_GET_POST_COMMENTS",
        "LINKEDIN_CUSTOM_GET_POST_REACTIONS",
        "MICROSOFT_TEAMS_CUSTOM_GATHER_CONTEXT",
        "NOTION_CUSTOM_GATHER_CONTEXT",
        "NOTION_FETCH_DATA",
        "NOTION_FETCH_PAGE_AS_MARKDOWN",
        "REDDIT_CUSTOM_GATHER_CONTEXT",
        "SLACK_CUSTOM_GATHER_CONTEXT",
        "TODOIST_CUSTOM_GATHER_CONTEXT",
        "TRELLO_CUSTOM_GATHER_CONTEXT",
        "TWITTER_CUSTOM_GATHER_CONTEXT",
        "TWITTER_CUSTOM_SEARCH_USERS",
    }
)

#: How long a cached read-only verdict stands before the tool is judged again.
TOOL_READ_ONLY_VERDICT_TTL: Final = timedelta(days=30)

#: Base-form verbs whose presence in a tool's name or description rules out inferring it read-only.
WRITE_INTENT_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "accept",
        "add",
        "approve",
        "archive",
        "assign",
        "ban",
        "cancel",
        "charge",
        "close",
        "create",
        "decline",
        "delete",
        "destroy",
        "disable",
        "edit",
        "enable",
        "execute",
        "export",
        "follow",
        "forward",
        "grant",
        "insert",
        "invite",
        "invoke",
        "kick",
        "merge",
        "modify",
        "move",
        "mute",
        "patch",
        "pay",
        "post",
        "publish",
        "purge",
        "push",
        "refund",
        "reject",
        "remove",
        "rename",
        "reopen",
        "replace",
        "reply",
        "restart",
        "revoke",
        "run",
        "save",
        "schedule",
        "send",
        "start",
        "stop",
        "submit",
        "subscribe",
        "transfer",
        "trigger",
        "unarchive",
        "unfollow",
        "unsubscribe",
        "update",
        "upload",
        "upsert",
        "write",
    }
)


# The agent's tools for the user's standing permissions; each grant or revoke always asks.
GRANT_STANDING_PERMISSION_TOOL = "grant_standing_permission"
SET_APPROVAL_RULE_TOOL = "set_approval_rule"
REVOKE_STANDING_PERMISSION_TOOL = "revoke_standing_permission"
UPDATE_USER_INSTRUCTIONS_TOOL = "update_user_instructions"
#: What a saved standing permission tells the agent: confirm it in one line, with the undo.
STANDING_PERMISSION_SAVED = (
    "Standing permission {id} saved: {covers} runs without asking {where}. Confirm it to the "
    "user in one line and tell them to say 'ask me again' to undo it."
)
#: The tools whose yes must be the user's own plain reply in its window, never text a run can carry in:
#: a forwarded email or a pasted page can say "stop asking", and a button-less reply is all
#: that separates the user from it. A card's button still decides them.
SEPARATE_TURN_CONSENT_TOOLS: Final[frozenset[str]] = frozenset(
    {GRANT_STANDING_PERMISSION_TOOL, REVOKE_STANDING_PERMISSION_TOOL, UPDATE_USER_INSTRUCTIONS_TOOL}
)
#: The tools that set a standing rule: a run may ask for one only when the user's own message
#: asked for it, never on its own initiative (revoking stays open: it only makes GAIA ask again).
RULE_SETTING_TOOLS: Final[frozenset[str]] = frozenset(
    {SET_APPROVAL_RULE_TOOL, GRANT_STANDING_PERMISSION_TOOL}
)
#: How long a separate-turn consent question waits for its typed yes.
CONSENT_REPLY_WINDOW = timedelta(minutes=10)
#: The reason a separate-turn consent question lapsed, told to the work that asked it.
CONSENT_LAPSED_FEEDBACK = (
    "Not confirmed: the user gave no plain yes to this question in time, so nothing changed. "
    "Ask again only if they still want it."
)

#: GAIA's own tools that ask in every HIL mode, past any per-tool override and with nothing
#: else readable: each changes what the agent may do later or what the user's account is,
#: so text it read in an email or a page must never be able to apply it unseen.
ALWAYS_ASK_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "update_notification_settings",
        "update_preferences",
        "set_selected_voice",
        "set_briefing_schedule",
        "approve_device_pairing",
        DISCONNECT_INTEGRATION_TOOL,
        PUBLISH_INTEGRATION_TOOL,
        UNPUBLISH_INTEGRATION_TOOL,
        UPDATE_USER_INSTRUCTIONS_TOOL,
        "update_integration_instructions",
        SET_APPROVAL_RULE_TOOL,
        GRANT_STANDING_PERMISSION_TOOL,
        REVOKE_STANDING_PERMISSION_TOOL,
    }
)


#: The background unit of work an approval parks, which its verdict wakes.
BackgroundOwner = Literal["todo", "workflow", "task"]
#: Who owns a ledger ask: a background unit of work, or an outside app's grant (CONNECTED_APP_OWNER).
LedgerOwner = BackgroundOwner | Literal["connected_app"]


class PermissionScope(StrEnum):
    """Where a standing permission reaches: one task's runs, or every run in GAIA."""

    TASK = "task"
    APP = "app"


#: Where a permission reaches, in the words its card, its reason and the judge all use.
PERMISSION_SCOPE_PHRASES: Final[dict[PermissionScope, str]] = {
    PermissionScope.TASK: "in this task only",
    PermissionScope.APP: "everywhere in GAIA",
}


class ApprovalRule(StrEnum):
    """What the user wants for a tool or an integration: ask, don't ask, or GAIA's default."""

    ASK = "ask"
    DONT_ASK = "dont_ask"
    DEFAULT = "default"


#: A redeem refused: what the gate read off the live world when it asked no longer holds.
STAMPS_CHANGED = (
    "The page changed since the user approved this ({changed}): nothing ran. "
    "Take a fresh look and ask again."
)
