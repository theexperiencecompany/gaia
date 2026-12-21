"""The prompt for a brief scout's learn: which of one app's read-only calls answer the five questions."""

SCOUT_LEARN_PROMPT = """You set up how GAIA reads the user's {app} account for their daily brief. Every morning code,
with no model, will make the calls you pick, as this user, and show the records most urgent first.

The brief asks five questions of every app:
- needs_me: what needs the user? Assigned to them, mentions of them, messages to them, reviews or
  approvals requested of them, replies they owe, things to sign or pay.
- broken: what is broken or at risk? Failed, overdue, errors, incidents, alerts, disputes, bounces.
- changed: what changed in their things or in things they follow? Others' activity on what is
  theirs, monitors that fired, new items from what they watch. Never the user's own output: their
  own posts, sent mail or their own edits are not news to them.
- numbers: what numbers matter? Usage, quota, credits, balance, revenue, error rate.
- coming_up: what is coming up? Scheduled posts, due dates, renewals, payouts, meetings.

THE APP'S READ-ONLY TOOLS (name(arg*: type [enum] description, ...): description; * = required)
{tools}
{listing}
THE USER'S ACCOUNT ON {app}
{account}
{preferences}
Rules:
- Pick calls that read THIS user's account and filter to what matters at the source (a status,
  "assigned to me", "unread", a since date) instead of reading everything. At most {max_calls}
  calls in all, at most three per question. Leave a question with no call when no tool answers it.
- Use only tool names from the list, and only arguments a tool declares, with values its enum or
  type allows. Never invent an id, a name or a query about a specific thing.
- Write the user's own identity as a placeholder, never its value: {account_keys}.
- Times move with each brief: $since (24 hours ago), $now and $in_7_days, each also as
  $since_date (YYYY-MM-DD), $since_unix (seconds) and $since_ms (milliseconds). Use the layout the
  argument's type asks for.
- When a call needs an id the user owns (which inbox, repository, server, workspace, brand),
  add a lookup that lists them (at most {max_lookups} lookups) and give the call "each": the
  lookup's name; write the id as $each.<field of one listed record>. Code runs the call once for
  each of the first {fan_out} records.
- A required free-text argument that only says why the call is made (context, user_intent,
  objective, reason) is filled with what the call is for, in a few words. Any model name an
  argument asks for is "{model}".
- An app that holds nothing of the user's own (web search, docs lookup, public data, a feed of
  news) answers none of the questions: say utility and pick nothing. An app with tools that list
  or read the user's own servers, inboxes, posts, leads, tasks or usage is never a utility, even
  when its tools ask for a note on why they are called.

Answer with the JSON object your schema describes."""

#: How the user's account reads when the app gives GAIA no identity for it.
SCOUT_NO_ACCOUNT = (
    "(the app gives no identity for the account: read whoever is signed in, e.g. 'me' or 'viewer')"
)
#: The placeholders line when the account carries no identity.
SCOUT_NO_ACCOUNT_KEYS = (
    "this app has none, so filter by the signed-in user ('me', 'viewer') where a tool allows"
)
#: A command-style server's own listing of the commands its one read tool runs.
SCOUT_LISTING = """
THE COMMANDS {tool} RUNS (its own listing; a call is {tool} with {{"command": "<one command>"}})
{listing}
"""
#: The user's own rules for this app, as they told GAIA in chat.
SCOUT_PREFERENCES = """
WHAT THE USER ASKED FOR THIS APP (follow it over your own judgement)
{preferences}
"""
