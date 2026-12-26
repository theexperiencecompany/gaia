"""Fixed prompt text the context sections inject, and the separators joining them.

Separated from the sections that place it so a wording change is a diff a
reviewer can read without also reading the fetch logic around it.
"""

from typing import Final, NamedTuple

from app.constants.execute import RAN_AS_ACCOUNT_KEY
from app.constants.integrations import (
    CONNECT_INTEGRATION_TOOL,
    DISCONNECT_INTEGRATION_TOOL,
    RENAME_INTEGRATION_ACCOUNT_TOOL,
    SET_PRIMARY_INTEGRATION_ACCOUNT_TOOL,
    ConnectMode,
)

#: Sections within the stable block are single lines or short line groups, so
#: they read as one block. Volatile sections are paragraphs and get a blank line.
STABLE_SECTION_JOIN = "\n"
VOLATILE_SECTION_JOIN = "\n\n"

MASCOT_NAME_LINE = "The user named you {name}."
MASCOT_SHELL_LINE = "They gave your round shell a {skin} finish."
MASCOT_WORN_LINE = "They put these on you: {worn}."
MASCOT_LOOK_NOTE = "Bring this up when they ask about you or your look, not otherwise."

BACKGROUND_EXECUTION_BANNER = (
    "🤖 BACKGROUND EXECUTION (no human is reading this turn)\n"
    "   - You were woken by a scheduled trigger. Nobody reads this turn as it runs.\n"
    "   - Do NOT ask clarifying questions in your output, present plans for approval, or seek "
    "confirmation.\n"
    '   - Do NOT produce conversational acknowledgements ("Sure, I\'ll…", "Let me know if…").\n'
    "   - Gated actions register persistent approval cards (never expire) instead of "
    "pausing: if a call comes back PENDING, leave it and move on to independent work "
    "or stop — the user decides on the card in this conversation, which shows in their "
    "chat list while it waits, and durable work resumes. "
    "If the step is not needed, withdraw it with a revoke before the run ends.\n"
    "   - Just execute. If only the user can unblock the work and no card can carry it (a "
    "choice with no standing instruction, a resource to share or pick, a login), call ask_user "
    "with that one question: it reaches them, this run waits, and their answer continues it.\n"
    "   - If an integration the task needs is not connected, do not retry it or search for "
    "its tools again. When the task cannot go on without it, ask_user to connect it "
    "(resume_when_connected); otherwise record it as not connected and carry on.\n"
    "   - Your output is consumed by the system, not a human. Be terse and action-only.\n"
    "   - Nothing of this run reaches the user except through your result: GAIA reads it "
    "and decides whether to message them. When they should hear something (the nudge "
    "this run exists to give, a question, news), say what they need to hear. You cannot "
    "know whether it gets sent, so never record it as sent, reminded or told."
)

#: Comms: pure capability awareness — it delegates via call_executor rather
#: than acting.
CONNECTED_INTEGRATIONS_HEADER = (
    "Connected integrations (delegate via call_executor; each holds multiple accounts). "
    "If asked to connect a listed one, name its accounts and ask if they want another:"
)

#: Comms: knows a device exists so it delegates local/file work rather than
#: guessing. It never touches files itself.
CONNECTED_DEVICES_HEADER = (
    "Connected devices (the user's own machines). For anything about the user's local "
    "files, folders, apps, or computer, delegate to the executor:"
)

#: The device's files live on the user's real machine; the sandbox is a cloud
#: container that CANNOT see them. Stops the executor answering "what's in my
#: downloads" by running ls in the sandbox.
EXECUTOR_CONNECTED_DEVICES_HEADER = (
    "CONNECTED DEVICES (user's real machines; sandbox cannot see them). Run commands with "
    "run_on_device(device_id, command) using the exact id verbatim (never the name). "
    "For servers listed under 'exposing:', activate_integration its integration_id (from "
    "list_devices) and use execute instead. Call list_devices for live status:"
)


class BuiltinOverlap(NamedTuple):
    """A built-in capability whose job a connected provider gets mistaken for."""

    subagent_id: str
    description: str
    provider_ids: frozenset[str]


#: Built-ins the manifest must spell out when one of these providers is
#: connected — left implicit, an executor once filed 8 GAIA todos as
#: "8 tasks created (Todoist)".
BUILTIN_CAPABILITY_OVERLAPS: Final[tuple[BuiltinOverlap, ...]] = (
    BuiltinOverlap(
        subagent_id="todos",
        description="Todos: GAIA's own todo list",
        provider_ids=frozenset({"todoist", "googletasks"}),
    ),
)

#: Renders to ``- Todos: GAIA's own todo list, not Todoist (todos)``.
BUILTIN_OVERLAP_LINE: Final[str] = "- {description}, not {providers} ({subagent_id})"

#: The activation variant of the header above. Same guarantee (call the tool even
#: for an unlisted integration, because the call is what renders the connect card),
#: but the executor acts on the integration itself instead of routing to a subagent.
EXECUTOR_ACTIVATION_CONNECTED_INTEGRATIONS_HEADER = (
    "CONNECTED INTEGRATIONS (live snapshot; trust over retrieve_tools). Call "
    "activate_integration(<id>) to use one, or to show the connect card for an unlisted app. "
    "Unknown app id -> connect_integration (skill gaia-integrations). Built-ins "
    "(reminders, todos, gaia_knowledge_guide, docgen) are always available:"
)

#: Shown wherever an integration's accounts are listed.
MULTI_ACCOUNT_INSTRUCTION: Final[str] = (
    "GAIA supports several accounts per integration. Listed accounts are live (win over memory; never reconnect a listed one). Default account "
    "applies unless you pass `account` to execute. Unnamed read ('my latest email'): call ALL "
    "connected accounts in parallel and label each result. Unnamed write: use default. Described "
    "account ('my work email'): pick if address/nickname/memory clearly matches and say which; "
    "otherwise ask one short question listing them (offer "
    f"{CONNECT_INTEGRATION_TOOL} mode='{ConnectMode.ADD_ACCOUNT}') and rename/save preference once "
    f"answered. Verify {RAN_AS_ACCOUNT_KEY}; if a named account fails, report it (never substitute). "
    f"Manage accounts with {CONNECT_INTEGRATION_TOOL} (mode='{ConnectMode.RECONNECT}'/'{ConnectMode.ADD_ACCOUNT}'), "
    f"{DISCONNECT_INTEGRATION_TOOL}, {SET_PRIMARY_INTEGRATION_ACCOUNT_TOOL}, {RENAME_INTEGRATION_ACCOUNT_TOOL}."
)

#: The comms agent sees the same account lists but acts on none of them.
COMMS_MULTI_ACCOUNT_NOTE: Final[str] = (
    "GAIA supports several accounts per integration. Listed accounts are live (win over memory; never say one needs connecting). Delegate account "
    "use/renames/changes to call_executor. Pass only accounts named in this message (if none, say "
    "'their Gmail', never an address or remembered failure); pass descriptions ('school email') "
    "verbatim. Save account-purpose notes with add_memory. In reports, cover every account used "
    "by listed name and only steps reported."
)

#: Activation runs once per conversation, so it points at the per-turn list
#: instead of copying accounts that can change before the next turn.
ACTIVATION_MULTI_ACCOUNT_POINTER: Final[str] = (
    "The user has several {integration} accounts, listed with {integration} in the connected "
    "integrations section. When one has a generic name and you learn whose it is, rename it "
    f"({RENAME_INTEGRATION_ACCOUNT_TOOL}) so later calls never mix them up."
)

#: What every block of remembered history says about itself. A memory of the
#: same login once answered "log me in" in place of the browser.
MEMORY_IS_PAST_NOTE = (
    "Past records only: never proof a current action ran or live state is unchanged."
)

MEMORY_RECALL_HEADER = f"From past conversations (dates show when). {MEMORY_IS_PAST_NOTE}"

SAID_BEFORE_HEADER = (
    "Past user words (oldest first; later wins). Weave in relevant likes/plans/ownership "
    "without reciting; ignore unrelated lines. search_conversations has full chats. "
    f"{MEMORY_IS_PAST_NOTE}"
)

CORE_MEMORY_HEADER = "Memory core:"

GAIA_KNOWLEDGE_HEADER = "About Gaia:"

#: One rule for every worker tier: the approval gate owns confirmation, not the prompt.
APPROVAL_GATE_RULE: Final[str] = (
    "APPROVALS: the approval gate owns confirmation. Call the tool directly; never ask "
    "the user to confirm in prose or with ask_user. If a call returns PENDING, the "
    "request is already with the user, so leave it for them to decide."
)

#: Tells the model its view is partial when the volatile block overruns the
#: ceiling in ``assemble``. Fixed text, so the notice does not itself grow with
#: the content it stands in for.
SECTION_CLIPPED_MARKER = "\n…[cut to bound prompt size]"
