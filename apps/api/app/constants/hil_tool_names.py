"""What a Composio tool's name says about asking the user first.

The ask-first lists in hil_destructive_tools.py name single tools. These rules decide every
other tool of a reviewed app, thousands of them, so a write nobody listed is never safe by
silence. The first rule that fits decides, so an exception stands above the rule it is out of.
A write no rule fits asks, and test_hil_tool_names.py fails until a rule says what it touches.
"""

from dataclasses import dataclass
import re
from typing import Final

from app.constants.hil import COMPOSIO_CUSTOM_READ_TOOLS


@dataclass(frozen=True)
class NameRule:
    """One kind of tool, told by the words of its name without the app's own name."""

    #: Why such a call asks, or why it is safe to run unasked.
    why: str
    #: Searched in the name written as _CREATE_AN_ISSUE_, so a whole word is _ISSUE_.
    names: re.Pattern[str]
    asks: bool
    #: The toolkits the rule is about; empty for all of them.
    apps: frozenset[str] = frozenset()


#: The verbs that make a thing or change it in place: with a safe kind of thing, a safe write.
_CHANGES: Final = (
    "ADD|APPEND|ASSIGN|BATCH|BULK|CHANGE|CLONE|CLOSE|CONVERT|COPY|CREATE|DUPLICATE|EDIT|IMPORT"
    "|INSERT|MARK|MODIFY|MOVE|PARTIAL|PARTIALLY|PATCH|QUICK_ADD|RENAME|REOPEN|REORDER|REPLACE"
    "|SAVE|SET|START|STOP|TRANSITION|UPDATE|UPLOAD|UPSERT"
)


def _safe(why: str, names: str, *apps: str) -> NameRule:
    return NameRule(why, re.compile(names), asks=False, apps=frozenset(apps))


def _safe_change(why: str, things: str, *apps: str) -> NameRule:
    return _safe(why, rf"^_(?:{_CHANGES})_(?:\w+_)?(?:{things})_", *apps)


def _asks(why: str, names: str, *apps: str) -> NameRule:
    return NameRule(why, re.compile(names), asks=True, apps=frozenset(apps))


_READS: Final = (
    _safe(
        "It only reads.",
        r"^_(?:AGGREGATE|AUDIT|BATCH_(?:GET|READ|RETRIEVE)|CHECK|COMPARE|COUNT|DOWNLOAD|EVALUATE"
        r"|EXPORT|FETCH|FILTER|FIND|GETS?|LISTS?|LOOKUP|PARSE|QUERY|READ|RENDER|RETRIEVES?"
        r"|RETURNS?|SEARCH|VERIFY|VIEW|WHO_AM_I)_",
    ),
    _safe(
        "It only reads: the app names the thing first and the reading after it.",
        r"^_(?:ACL|ADMIN_APPS_\w+|ADMIN_CONVERSATIONS|AUTHORIZATION|AUTH_USER_\w+|CALENDAR_LIST"
        r"|CHATS|CLICK_UP|COLORS|EVENTS|FILES|FREE_BUSY|FULL_ARCHIVE|NEARBY|POST|RECENT|SCIM"
        r"|SETTINGS|SETTINGS_SEND_AS|SPACE|TEAMS|TEXT|USER|VALUES)"
        r"_(?:GET|INSTANCES|LIST|LOOKUP|QUERY|SEARCH)_",
    ),
    _safe(
        "It reads what the app shows, or says who is signed in.",
        r"^_(?:API_ROOT|API_TEST|BOOKMARKS_BY_USER|FOLLOW(?:ERS|ING)_BY_USER_ID"
        r"|MAP_A_COMMIT_AUTHOR|POSTS_LABEL_STREAM|POST_USAGE|RTM_CONNECT|RTM_START"
        r"|SHARED_HIERARCHY|SPREADSHEETS_VALUES_BATCH_GET_BY_DATA_FILTER"
        r"|START_REAL_TIME_MESSAGING_SESSION|TEST_AUTH|USER_HOME_TIMELINE_BY_USER_ID)_",
    ),
    _safe(
        "It works an answer out and keeps nothing.",
        r"^_(?:ANALYSE_EXPRESSION|CREATE_JQL_AUTOCOMPLETEDATA|GENERATE_IDS"
        r"|GENERATE_RELEASE_NOTES_CONTENT_FOR_A_RELEASE)_",
    ),
    _safe("A map is only looked at.", r"^_\w+_$", "GOOGLE_MAPS"),
)

_EXCEPTIONS: Final = (
    _asks(
        "It reaches other people, whatever it sends.",
        r"^_(?:FORWARD|INVITE|PUBLISH|REPLY|SEND(?!_FILE_UPLOAD_)|SHARE|SUBMIT)_",
    ),
    _safe(
        "Teammates read a comment in their own work tool as part of the work, and it can be edited or deleted.",
        r"^_(?:ADD|CREATE|UPDATE)_(?!\w*PREFS_)(?:\w+_)?COMMENTS?_|^_CREATE_PROJECT_STATUS_UPDATE_"
        r"|^_UPDATE_ACTIONS_(?:TEXT_)?BY_ID_ACTION_",
        "AIRTABLE",
        "ASANA",
        "CLICKUP",
        "JIRA",
        "LINEAR",
        "NOTION",
        "TODOIST",
        "TRELLO",
    ),
    _safe(
        "Teams makes the meeting and its link, and invites nobody.",
        r"^_CREATE_MEETING_$",
        "MICROSOFT_TEAMS",
    ),
    _safe(
        "Taking an attachment off an event gives its guests nothing new.",
        r"^_DELETE_(?:\w+_)?EVENTS?_ATTACHMENTS?_",
        "OUTLOOK",
    ),
    _safe(
        "A new team folder or shared drive has nobody else in it, and a name can be changed back.",
        r"^_(?:CREATE|RENAME)_TEAM_FOLDER_|^_CREATE_TEAM_DRIVE_",
        "DROPBOX",
        "GOOGLEDRIVE",
    ),
    _safe(
        "Ending a webhook, or renaming one, sends nothing new out of the account.",
        r"^_DELETE_(?:\w+_)?WEBHOOKS?_|^_UPDATE_WEBHOOKS_DESCRIPTION_",
        "CALENDLY",
        "TRELLO",
    ),
    _safe(
        "Putting back or undoing an earlier call opens nothing new.",
        r"^_(?:RESTORE|UNARCHIVE|UNRETWEET|UNTRASH)_",
    ),
    _safe(
        "A cache is filled again by itself, and a fork only takes in what its source already shows.",
        r"_CACHE_|^_SYNC_A_FORK_",
        "GITHUB",
    ),
    _safe("A draft is seen by the user alone until it is sent.", r"_DRAFT_"),
    _safe(
        "A reaction, star, vote or bookmark says nothing in words, and the reverse call undoes it.",
        r"_(?:BOOKMARKED|BOOKMARKS|LIKE_POST|REACTION|REACT_TO_POST|(?:BOARD_)?STARS?|STICKERS|UNLIKE_POST"
        r"|UNSTAR|VOTED)_",
    ),
    _safe(
        "A label, tag or category sorts things.",
        r"_(?:CATEGORY|LABELS?|TAGS?)_(?!OBJECT_|PROTECTION_)",
    ),
    _safe(
        "What the user is told about, and what they have read, is theirs alone.",
        r"_(?:DISMISS|DND|MARK_\w*(?:DONE|READ|VIEWED|SEEN)|MARK_SEEN|NOTIFICATIONS?|READ_CURSOR"
        r"|REMINDER|SNOOZE|SUBSCRIBED|(?:REPOSITORY|THREAD)_SUBSCRIPTION|USER_DO_NOT_DISTURB)_",
    ),
    _safe(
        "A pin, a mute or a followed account is a view of the user's own, and the reverse call undoes it.",
        r"^_(?:FOLLOW|MUTE|PIN|PINS|UNFOLLOW|UNMUTE|UNPIN)_",
    ),
    _safe(
        "The user's own profile and preferences.",
        r"_(?:MEMBERS?_(?:S_)?(?:AVATAR|BIO|BOARD_BACKGROUND|BY_ID_MEMBER|CUSTOM|FULL_NAME"
        r"|INITIALS|PREFS|SAVED|SUMMARY|USERNAME)|MY_PREFS|SESSIONS)",
        "TRELLO",
    ),
    _safe(
        "Who a card is assigned to, inside the user's own board.", r"_CARDS_ID_MEMBERS_", "TRELLO"
    ),
    _safe(
        "A placeholder in the user's own event template, not a key.",
        r"_TOKEN_(?:TO|FROM|ON)_EVENT_TEMPLATE_",
        "HUBSPOT",
    ),
    _safe(
        "A link or an attendance note only the user sees until they pass it on.",
        r"^_(?:CREATE_SHARE|UPDATE_PRIVATE_LINK|(?:DELETE_)?INVITEE_NO_SHOW)_",
        "CALENDLY",
        "CAL",
    ),
)

_ASKS_FIRST: Final = (
    _asks(
        "People read it: a comment, a reply, a review, a discussion, a status report.",
        r"_(?:COMMENTS?|DISCUSSION|REPL(?:Y|IES)|REVIEW|REVIEWERS|PROJECT_STATUS_UPDATE)_",
    ),
    _asks(
        "A secret, a key or a sign-in opens the account to whoever holds it.",
        r"_(?:AUTHORIZATION|CREDENTIALS?|KEY_GENERATE|OAUTH|OIDC(?:SUBJECT)?|SECRETS?|TOKENS?)_",
    ),
    _asks(
        "It says who may see or do what.",
        r"_(?:ACCESS|ACL|ALLOWED_ACTIONS|ALLOWLIST|APP_INSTALLATION|BLOCK_A_USER|FILE_REQUEST"
        r"|FOLDER_POLICY|(?:FOR)?GITHUB_ACTIONS|GUEST|INTERACTION_RESTRICTIONS"
        r"|INVITATION|LOCK|MEMBER|MEMBERS|MEMBERSHIP|PERMISSIONS?|POLICY|PREFS_COMMENTS"
        r"|PREFS_VOTING|PROTECTION|REPOSITORY_ACTIONS|ROLES?|RULESET|SECONDARY_EMAILS"
        r"|SHARED_LINK|SHARING|UNBLOCK_A_USER|UNLOCK|UNSHARE|VISIBILITY)_",
    ),
    _asks(
        "It joins another account or program to the user's own.",
        r"_(?:CONNECT|CONNECTION|DISCONNECT|IMAP_SETTINGS|POP_SETTINGS|RUNNER|JITRUNNER"
        r"|WEBHOOKS?)_",
    ),
    _asks(
        "An address the account can be signed in or recovered with.", r"_EMAIL_ADDRESS_", "GITHUB"
    ),
    _asks(
        "It changes something a whole team or company shares.",
        r"_(?:ENTERPRISE|ORG|ORGANIZATIONS?|TEAMS?|UPDATE_DRIVE)_",
    ),
    _asks("A group decides who gets what.", r"_GROUP_", "DROPBOX", "JIRA", "SLACK"),
    _asks(
        "Other people see it at once.",
        r"^_(?:CREATE_CHANNEL|CREATE_CHANNEL_BASED_CONVERSATION|CUSTOMIZE_URL_UNFURL"
        r"|LEAVE_A_CONVERSATION|SET_A_CONVERSATION_S_PURPOSE|SET_THE_TOPIC_OF_A_CONVERSATION)_",
        "SLACK",
    ),
    _asks(
        "A meeting or a call has other people in it.",
        r"_(?:CALL|CONFERENCE|MEETING)_(?!APP_|RECORDING_)",
    ),
    _asks("It says who may join the user's meeting.", r"^_UPDATE_SPACE_", "GOOGLEMEET"),
    _asks(
        "It puts something where the public or the project's users find it.",
        r"_(?:FORK|GITHUB_APP|PAGES|POST_IG_USER_MEDIA|RELEASE_ASSET|SECURITY_VULNERABILITY)_",
    ),
    _asks("Everyone who uses the branch loses it under its old name.", r"^_RENAME_A_BRANCH_"),
    _asks(
        "It turns a security check on or off.",
        r"_(?:CODE_SCANNING|VULNERABILITY_REPORTING)_",
    ),
    _asks(
        "An event's guests get what is attached to it.", r"_EVENTS?_ATTACH(?:MENTS?)?_", "OUTLOOK"
    ),
    _asks(
        "It goes on acting by itself, on mail or on contacts, after the call.",
        r"^_CREATE_(?:FILTER|WORKFLOW)_",
        "GMAIL",
        "HUBSPOT",
    ),
)

_REMOVALS: Final = (
    _safe(
        "The app keeps what was archived or deleted, and it can be put back.",
        r"^_(?:ARCHIVE|DELETE_(?:BATCH|FILE|FILE_OR_FOLDER)|REMOVE_DEAL|TRASH_FILE)_",
        "DROPBOX",
        "GOOGLEDRIVE",
        "HUBSPOT",
        "NOTION",
        "TODOIST",
    ),
    _safe(
        "Outlook keeps deleted mail, contacts and tasks among the deleted items.",
        r"^_DELETE_(?:\w+_)?(?:CONTACTS?|FOLDERS?|MESSAGES?|TODO_TASK)_(?!\w*(?:ATTACHMENTS?|RULE)_)",
        "OUTLOOK",
    ),
    _safe(
        "A setting, a rule or a note of an app's own, which the user can make again as it was.",
        r"^_DELETE_(?:\w+_)?(?:CALENDAR_FROM_GROUP|DESTINATION_CALENDAR|EXTENS\w*|OVERRIDE|PROPERTY"
        r"|RULE|SCHEDULE|SELECTED_CALENDARS|SELECTED_SLOT|SOCIAL_ACCOUNTS\w*|PROFILE_PHOTO|POWER_UP\w*)_",
    ),
    _safe(
        "A document or a sheet keeps every earlier version of itself.",
        r"^_(?:CLEAR|DELETE|UNMERGE)_(?:BASIC_FILTER|CONTENT_RANGE|DIMENSION|FOOTER|HEADER"
        r"|NAMED_RANGE|PARAGRAPH_BULLETS|SHEET|TABLE|VALUES)_|_VALUES_BATCH_CLEAR_",
        "GOOGLEDOCS",
        "GOOGLESHEETS",
    ),
    _safe("The page's history keeps the block.", r"^_DELETE_BLOCK_", "NOTION"),
    _safe(
        "It takes one thing off another and leaves both in place, so it can be added again.",
        r"^_(?:DELETE_(?:CHILD|DEPENDENCY|PARENT|TASK_LINK)|REMOVE_(?:ASSET_ASSOCIATION|ASSIGNEES"
        r"|ASSOCIATION_FROM_SCHEMA|CUSTOM_FIELD_VALUE|FILE_PROPERTIES|FOLLOWER|TASK_FROM_LIST"
        r"|WATCHER))_",
    ),
    _safe(
        "A time entry, a checklist item, an allocation or a view is made again as it was in one call.",
        r"^_DELETE_(?:\w+_)?(?:ALLOCATION|CHECKLIST_ITEM|TIME_TRACKED|VIEW|WORKLOG)_",
        "ASANA",
        "CLICKUP",
        "JIRA",
        "TRELLO",
    ),
    _safe(
        "Asana keeps a deleted task in its trash, where it can be restored.",
        r"^_DELETE_TASK_",
        "ASANA",
    ),
    _safe("A contact typed in by hand is typed in again.", r"^_DELETE_MANUAL_CONTACTS_", "DROPBOX"),
    _asks(
        "What it deletes may be gone for good.",
        r"^_(?:CLEAR(?!_STATUS_)|DELETE|EMPTY|ERASE|PURGE|REMOVE|WIPE)_",
    ),
)

_CHANGES_KEPT_IN: Final = (
    _safe_change(
        "Work the user tracks, which can be edited back, reopened or moved again.",
        r"ALLOCATION|BOARDS?|CARDS?|CHECKLISTS?|DEPENDENCY|ENUM_OPTION|FIELD|FIELD_VALUE|FOLDER"
        r"|FOLDERLESS_LIST|GOAL|ISSUES?|KEY_RESULT|LISTS?|MILESTONE|PROJECT|SECTION|SPACE|SPRINT"
        r"|SUBTASK|SUPPORTING_RELATIONSHIP|TASKS?|TIME_ENTRY|TIME_TRACKED|VERSION|VIEW"
        r"|WORKLOG|WORKSPACE|WORKSPACE_LOGO",
    ),
    _safe("The user's own time, logged for themselves.", r"^_TRACK_TIME_", "CLICKUP"),
    _safe_change(
        "A record in the user's own base or CRM, which nobody is told of.",
        r"AB_TEST_VARIATION|ASSET_ASSOCIATION|ASSOCIATION|BASE|CALLING_\w+|CALL_RECORDING_SETTINGS"
        r"|CAMPAIGNS?|COMPAN(?:Y|IES)|CONTACTS?|CRM_\w+|DEALS?|EMAILS?|EVENT_TEMPLATE"
        r"|FEEDBACK_SUBMISSIONS?|LINE_ITEMS?|MARKETING_EMAIL|NOTE|OBJECTS?|OBJECT_SCHEMA"
        r"|PIPELINE|PRODUCTS?|PROPERT(?:Y|IES)|QUOTES?|RECORDS?|TABLE|TICKETS?"
        r"|TIMELINE_EVENTS?|VIDEO_CONFERENCE_APP_SETTINGS",
        "AIRTABLE",
        "GMAIL",
        "HUBSPOT",
        "OUTLOOK",
    ),
    _safe(
        "The user's own CRM data and the settings of their own calling app.",
        r"^_(?:CANCEL_ACTIVE_IMPORT|CONFIGURE_CALLING_EXTENSION_SETTINGS"
        r"|INITIATE_DATA_IMPORT_PROCESS|UPDATE)_$",
        "HUBSPOT",
    ),
    _safe_change(
        "The user's own documents and files, which keep earlier versions.",
        r"BATCH|BLOCKS?|BLOCK_CHILDREN|BULLETS|CANVAS|CHART|CHILD|COLUMN"
        r"|CONDITIONAL_FORMAT|CONTENT|DATABASE|DATA_VALIDATION"
        r"|DIMENSION|DOCUMENT|DRIVE|FILE|FILTER|FOOTER|FOOTNOTE|FROM_NL|HEADER|IMAGE|MARKDOWN"
        r"|NAMED_RANGE|PAGE|PAGE_BREAK|PAPER_\w+|PARENT|PROPERT(?:Y|IES)|ROWS?|RULE|SHEET"
        r"|TABLE\w*|TEXT|TEXT_ACTION|TOC|VALUES",
        "DROPBOX",
        "GOOGLEDOCS",
        "GOOGLEDRIVE",
        "GOOGLESHEETS",
        "NOTION",
        "SLACK",
    ),
    _safe(
        "It works on the user's own files or sheet, which keep earlier versions.",
        r"^_(?:BATCH_UPDATE|EXECUTE_SQL|FINISH_UPLOAD_SESSION|FORMAT_CELL|HIDE_DRIVE"
        r"|MUTATE_CONDITIONAL_FORMAT_RULES|OVERWRITE_FILE_PROPERTIES|SAVE_COPY_REFERENCE|SAVE_URL"
        r"|SHEET_FROM_JSON|SPREADSHEETS_SHEETS_COPY_TO|SPREADSHEETS_VALUES_APPEND"
        r"|UNHIDE_DRIVE|(?:UN)?MOUNT_FOLDER|VALUES_UPDATE)_",
    ),
    _safe(
        "An upload is seen by nobody until something else posts or attaches it.",
        r"_(?:ATTACHMENTS?|RESUMABLE_UPLOAD|SEND_FILE_UPLOAD|UPLOAD|UPLOAD_SESSION)_"
        r"|^_(?:CREATE_(?:CAROUSEL|MEDIA)_CONTAINER|UPLOAD_(?:LARGE_)?MEDIA)_",
    ),
    _safe_change(
        "The user's own mailbox, contacts and calendars, with nothing sent.",
        r"CALENDARS?|CALENDAR_GROUP|EVENT_EXTENSION|EVENTS_EXTENSIONS|FOLDERS?|INFERENCE\w*"
        r"|LANGUAGE_SETTINGS|MESSAGES?|MESSAGE_EXTENSION|MSG_EXT",
        "GMAIL",
        "GOOGLECALENDAR",
        "OUTLOOK",
    ),
    _safe(
        "The user's own view of their calendars, kept in step with the ones they can already read.",
        r"^_(?:CALENDARS_UPDATE|CALENDAR_LIST_(?:DELETE|INSERT|PATCH|UPDATE)|EVENTS_IMPORT|SYNC_EVENTS)_",
        "GOOGLECALENDAR",
    ),
    _safe(
        "It ends a watch, and nothing new leaves the account.", r"^_(?:CHANNELS_STOP|STOP_WATCH)_"
    ),
    _safe(
        "The hours the user can be booked in and their own booking page, which nobody is told of.",
        r"_(?:AVAILABILITY|BOOKING_ABSENT|CALENDAR_ENTRY|CONFERENCING_APP|DESTINATION_CALENDAR"
        r"|EVENT_TYPE|ICS_FEEDS|SCHEDULE|SCHEDULING_LINK|SELECTED_CALENDARS?|SLOT)_",
        "CAL",
        "CALENDLY",
    ),
    _safe("A meeting link only the user has.", r"^_CREATE_MEET_", "GOOGLEMEET"),
    _safe(
        "The user's own profile, status and preferences, set again at any time.",
        r"_(?:AUTHENTICATED_USER|EMOJI|EMOJI_ALIAS_IN_SLACK|PREFERENCES?|PRESENCE|PROFILE_\w+"
        r"|SET_ACTIVE|STATUS)_$|^_UPDATE_REPOSITORY_PREFERENCES_",
        "CAL",
        "DROPBOX",
        "GITHUB",
        "SLACK",
    ),
    _safe(
        "Opening, joining or closing a conversation says nothing in it.",
        r"^_(?:CLOSE_DM|JOIN_AN_EXISTING_CONVERSATION|OPEN_DM)_",
        "SLACK",
    ),
    _safe(
        "Work inside a repository that adds to it or runs its checks again; its history keeps the rest.",
        r"^_(?:ADD_STATUS_CHECK_CONTEXTS|CANCEL_A_WORKFLOW_RUN|ENABLE_A_WORKFLOW"
        r"|REREQUEST_A_CHECK|RE_RUN|UPLOAD_AN_ANALYSIS|(?:CREATE|CREATE_OR_UPDATE|REPLACE|UPDATE)"
        r"_(?:AN?|ALL|CUSTOM)_(?:AUTOLINK|BLOB|CHECK|COMMIT|ENVIRONMENT|PROPERTY_VALUES"
        r"|PULL_REQUEST|REFERENCE|REPOSITORY_(?:PROJECT|TOPICS|VARIABLE)|SNAPSHOT|TAG_OBJECT"
        r"|TREE|USER_PROJECT))_",
        "GITHUB",
    ),
    _safe_change("A machine of the user's own that stops by itself.", r"CODESPACE", "GITHUB"),
    _safe("It asks X for a file of ids to clean up the user's own data by.", r"_COMPLIANCE_JOB_"),
)

NAME_RULES: Final[tuple[NameRule, ...]] = (
    *_READS,
    *_EXCEPTIONS,
    *_ASKS_FIRST,
    *_REMOVALS,
    *_CHANGES_KEPT_IN,
)


def name_rule(toolkit: str, tool_name: str) -> NameRule | None:
    """Return the rule a tool's name falls under, or None for a write no rule knows."""
    app = toolkit.upper()
    own = tool_name.removeprefix(f"{app}_").removeprefix("CUSTOM_")
    # A second version of a tool (UPDATE_TASK2) does what the first one does.
    words = f"_{re.sub(r'[0-9]', '', own)}_"
    return next(
        (
            rule
            for rule in NAME_RULES
            if (not rule.apps or app in rule.apps) and rule.names.search(words)
        ),
        None,
    )


def asks_by_name(toolkit: str, tool_name: str) -> bool:
    """Whether a tool nobody listed asks first; a write no rule knows does."""
    if tool_name in COMPOSIO_CUSTOM_READ_TOOLS:
        return False
    rule = name_rule(toolkit, tool_name)
    return rule is None or rule.asks
