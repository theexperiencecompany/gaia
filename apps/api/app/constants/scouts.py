"""Brief scouts: one per connected integration, watching what needs the user now or soon."""

from datetime import timedelta
from typing import Final

#: Integrations another part of the brief already covers: mail through the inbox desk,
#: the day's events through the calendar section. A scout there would count them twice.
SCOUTED_ELSEWHERE: Final[frozenset[str]] = frozenset({"gmail", "googlecalendar"})
#: A link a person opens; an app's REST host (api.github.com) answers it with JSON, not a page.
API_HOST_LABEL: Final[str] = "api"
#: The flag an app sets on an archived item or on what holds it (GitHub: repository.archived).
ARCHIVED_KEY: Final[str] = "archived"

#: Graph steps a learn run may take; each tool call costs two (the model turn and the call). A
#: command-style server (one tool running every operation) needs search, info, then call per
#: read: PostHog's learn reached its data on its 13th call. Spend and wall clock still bound it.
SCOUT_LEARN_RECURSION_LIMIT: Final[int] = 40
#: Wall clock a learn run gets before it is abandoned as a skipped scout; PostHog's 16-call learn
#: took 95 s.
SCOUT_LEARN_TIMEOUT: Final = timedelta(seconds=180)
#: Wall clock one scout gets, learn or replay, before it is skipped so the next scout still runs.
SCOUT_TURN_TIMEOUT: Final = timedelta(minutes=5)
#: Scouts one brief runs at once; each holds an app connection, so the rest wait their turn.
SCOUT_CONCURRENCY: Final[int] = 4
#: Wall clock all of one brief's scouts get together; a scout still waiting or running at
#: the cap is skipped, so a user with many slow apps never holds their brief past it.
SCOUT_TIME_CAP: Final = timedelta(minutes=10)
#: How long before a brief's slot its scouts are refreshed on the scout queue: past the cap,
#: so the refreshed results are waiting when the brief starts.
SCOUT_REFRESH_LEAD: Final = timedelta(minutes=15)
#: The ARQ task that refreshes one brief's scouts ahead of its slot.
REFRESH_SCOUTS_TASK: Final[str] = "refresh_scouts"
#: Redis key holding a user's refreshed scout results until their brief takes them (v2: with fetched_at).
SCOUTS_REFRESHED_KEY: Final[str] = "scouts:refreshed:v2:{user_id}"
#: How long refreshed results wait for their brief; a brief that never came leaves them to expire.
SCOUTS_REFRESHED_TTL: Final = timedelta(hours=1)
#: Safety ceiling on read-only tools bound onto one learn run (provider caps sit near 128);
#: past it the tools most relevant to SCOUT_TOOL_QUERY are bound.
SCOUT_MAX_BOUND_TOOLS: Final[int] = 100
#: What a learn run looks for, as the tool index is searched for it.
SCOUT_TOOL_QUERY: Final[str] = (
    "what needs my attention: my notifications, items assigned to me, review requests, "
    "mentions, messages waiting on my reply, open tasks due soon or overdue, pending approvals"
)

#: Rows of each list a learn run's model sees of a tool result: enough to read its shape and
#: judge its items, never a whole backlog (one Linear list once read 337k chars into context).
SCOUT_LEARN_SAMPLE_ROWS: Final[int] = 5
#: Longest text value a learn run's model sees inside a sampled result.
SCOUT_LEARN_SAMPLE_TEXT_CHARS: Final[int] = 300
#: Longest result a learn run's model sees when it is not JSON. A server's own guide must fit in
#: one call (PostHog's is 30,718 chars); cut shorter, the learn spends its calls paging it.
SCOUT_LEARN_SAMPLE_CHARS: Final[int] = 32_000

#: Longest one criterion a scout keeps; a learn run's longer text is cut, never stored whole.
SCOUT_CRITERION_MAX_CHARS: Final[int] = 200

#: Safety ceiling on signals one scout may hand the brief: a runaway list, not a quota.
SCOUT_SIGNAL_CEILING: Final[int] = 50
#: The arguments by which a scout's call asks for a page of results: a page that comes back full
#: may have more behind it, so the read cannot be proven complete.
SCOUT_PAGE_SIZE_ARGS: Final[frozenset[str]] = frozenset(
    {
        "limit",
        "first",
        "per_page",
        "page_size",
        "pageSize",
        "max_results",
        "maxResults",
        "count",
        "top",
    }
)
#: How long the brief remembers an item no brief has seen since; the TTL index expires the rest.
SIGNAL_MEMORY_RETENTION: Final = timedelta(days=90)
#: How recently an app must say an item was created for a brief to call its first sighting new.
SIGNAL_NEW_WITHIN: Final = timedelta(days=1)

#: What one user's scouts may spend in a UTC day before the rest are skipped. Scouts book
#: here, never into the user's own allowance, so the brief writer is never starved by them.
SCOUT_DAILY_COST_CEILING_USD: Final[float] = 0.05
#: The tally counts whole micro-dollars, so concurrent increments add up exactly.
SCOUT_SPEND_MICROS_PER_USD: Final[int] = 1_000_000
#: Redis tally of that spend, in micro-dollars, per user per UTC day.
SCOUT_SPEND_KEY: Final[str] = "scouts:spend:{user_id}:{day}"
SCOUT_SPEND_TTL_SECONDS: Final[int] = 2 * 24 * 60 * 60

#: A baseline read's tool, by the verbs its name carries, best first: what is new for the
#: user, then a plain list, then a search, then a lookup. A name with none ranks last.
BASELINE_VERB_RANKS: Final[tuple[frozenset[str], ...]] = (
    frozenset({"recent", "notifications", "inbox", "unread", "assigned"}),
    frozenset({"list", "all"}),
    frozenset({"search", "find", "query"}),
    frozenset({"get", "fetch", "read", "retrieve"}),
)
#: What a baseline call sends for a required plain-text argument, often a server's "why you are
#: calling" note: the call is GAIA reading the app for the user's brief.
BASELINE_CALL_REASON: Final[str] = "Read what is new in this account for the user's daily brief"
#: The step a baseline read replays its one call as.
BASELINE_STEP_ID: Final[str] = "baseline"
#: How much of a baseline call's text answer (an MCP tool's failure) the skip keeps as its reason.
BASELINE_TEXT_ANSWER_CHARS: Final[int] = 200
#: Keys the reader maps an item's fields by when no recipe names them; the first one held is read.
#: The id keys' order is what keeps an item's id the same across relearns.
READER_ID_KEYS: Final[tuple[str, ...]] = ("id", "uuid", "key", "identifier", "number", "slug")
READER_TITLE_KEYS: Final[tuple[str, ...]] = (
    "title",
    "name",
    "subject",
    "summary",
    # Todoist names a task's words content.
    "content",
    "display_name",
    "displayName",
    "text",
    "message",
    "description",
)
READER_URL_KEYS: Final[tuple[str, ...]] = (
    "url",
    "html_url",
    "web_url",
    "webUrl",
    "permalink",
    "link",
)
READER_STATE_KEYS: Final[tuple[str, ...]] = ("state", "status")
#: Longest title a prose unit's first line gives its record; the whole unit is its text.
PROSE_TITLE_CHARS: Final[int] = 120
READER_DUE_KEYS: Final[tuple[str, ...]] = (
    "due_at",
    "dueAt",
    "due_date",
    "dueDate",
    "due_on",
    "due",
    "deadline",
)
READER_PEOPLE_KEYS: Final[tuple[str, ...]] = (
    "assignees",
    "assignee",
    "requested_reviewers",
    "author",
    "from",
    "sender",
    "owner",
    "user",
)
READER_CREATED_KEYS: Final[tuple[str, ...]] = (
    "created_at",
    "createdAt",
    "created_time",
    "created",
)
READER_UPDATED_KEYS: Final[tuple[str, ...]] = (
    "updated_at",
    "updatedAt",
    "last_edited_time",
    "modified_at",
    "updated",
)

#: Wait before the next learn after the 1st, 2nd and 3rd-or-later failed learn in a row.
SCOUT_RELEARN_BACKOFF: Final[tuple[timedelta, ...]] = (
    timedelta(days=1),
    timedelta(days=3),
    timedelta(days=7),
)

#: Briefs in a row a working scout's app may fail to answer before the scout learns again:
#: an outage or rate limit passes, while calls the app now refuses for good never will.
SCOUT_REPLAY_FAILURES_BEFORE_RELEARN: Final[int] = 3

#: The ARQ task a newly connected integration enqueues so the next brief already scouts it.
LEARN_SCOUT_TASK: Final[str] = "learn_scout"
#: The ARQ task a disconnect defers, dropping the scout and its memory unless the app came back.
FORGET_SCOUT_TASK: Final[str] = "forget_scout"
#: How long a disconnected app's scout and memory wait for a reconnect before they are dropped:
#: a reconnect inside it keeps both, so items the brief already showed are never news again.
SCOUT_FORGET_GRACE: Final = timedelta(days=7)

#: Keys an app names a person object by, in the order the first present one is read.
PERSON_NAME_KEYS: Final[tuple[str, ...]] = (
    "name",
    "display_name",
    "displayName",
    "full_name",
    "username",
    "login",
    "email",
    "emailAddress",
)

#: The identity keys of a connected account that name the person who connected it, never their
#: workspace or team: a person on an item holding one of these values is the user.
ACCOUNT_PERSON_KEYS: Final[frozenset[str]] = frozenset({"email", "username", "user_id"})
#: Keys an app identifies a person object by, beyond its name: the user is matched on these too.
PERSON_ID_KEYS: Final[tuple[str, ...]] = ("id", "user_id", "login", "username", "email")

#: What a learn run's graph is metered and logged as.
SCOUT_AGENT_NAME: Final[str] = "brief_scout"
