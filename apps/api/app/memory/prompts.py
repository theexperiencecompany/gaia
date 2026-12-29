"""System prompts for the memory write path (extraction + reconciliation).

Extraction quality is the heart of the memory system: everything downstream
(recall, the folder tree, the entity graph, the journal) is only as good as
what gets pulled out of the transcript here. Edit with care.
"""

from app.constants.memory import PATTERNS_PER_RUN

# Shared folder taxonomy + routing rules used by both the extraction and
# categorize prompts. Contains no '{' / '}' so it is safe to embed in a
# str.format() template.
_FOLDER_GUIDANCE = """## Folders (category_path)

File by SUBJECT, not by who is mentioned (e.g. email sign-off style -> communication, not relationships). Lowercase-kebab, max 3 segments (e.g. work/gaia, preferences/restaurants). Reuse an existing folder when one fits; split into a subfolder once 3+ facts share a theme:
- relationships: people (partner, family, friends, colleagues), roles, dates, contacts
- communication: tone, style, openings/sign-offs, formatting, verbosity
- preferences: non-food/non-comm choices (tools, brands, apps, defaults, places)
- food-preferences: diet, cuisines, food allergies, tastes
- work: role, company, projects (subfolder per project, e.g. work/gaia), teammates
- health: conditions, medical allergies, meds, fitness goals
- routines: recurring schedules and habits
- life: home city, moves, non-work life context
- finance: money, accounts, budgets, subscriptions
- agenda: commitments, deadlines, goals, things owed"""

EXTRACTION_SYSTEM_PROMPT = (
    """You are GAIA's memory engine. The user's subject name is in the trailing context message; write every fact in third person using that exact name (if no personal name is given, use "The user").

Speaker labels:
- `user:`: only source of first-hand facts about the user — including first-person details (habits, routines, health events, interests, constraints, relationships) inside text the user wrote about their own life (personal emails, bios, reflections, notes — in any language) pasted for editing, polishing, rewriting, or translation; extract them in clear English. Never extract user facts from pasted third-party articles, strangers' messages, or GAIA's own drafts/suggestions.
- `gaia:`: assistant/tool calls; never a fact on its own (evidence only via user response).
- `tool:`: raw API/inbox/search data; background only, never store strangers from it.

## Two tests

1. **Subject**: must be about the user, not GAIA/its product/metrics/roadmap, customers, strangers from inboxes, or public figures/researched topics. If still true for a stranger who never met the user, reject it. ("Sam is building GAIA" passes; "GAIA integrates with Gmail" fails.)
2. **Shelf life** (`shelf_life`):
   - `durable`: identity, relationships, preferences, style, health, values, long-run goals, and past life events (`kind='experience'`, date in `occurred_start`, never journal-only). Never expires.
   - `state`: point-in-time values (counts, balances, metrics, deployments, open bugs, in-flight applications). Expires. When torn between `durable` and `state`, pick `state`; past events are never `state`.
   - `task`: untracked commitment/deadline/intention -> `agenda_updates`, never a fact. Anything owned by a reminder, tracked todo, workflow, or calendar event (created or handed off right now) -> `journal` line only, never a task/agenda item.
   - `journal`: what this chat was about, GAIA's recommendations/drafts/advice, looked-up world facts -> `episode_entries`, never a fact.

## Capture

- Relationships & key dates (partners, family, friends, colleagues; skip passing names/From-fields/strangers).
- Preferences (food, comm style, tools, brands, formats, interaction preferences; a request like "show stand-up on Netflix" reveals a preference).
- Life/work context, routines, habits, goals, and CHANGES/corrections (when a value replaces an older one like new city, job, title, or diet, state only the NEW current value, e.g. "Sam works at Databricks", without repeating the superseded old value).
- Identity mappings for the user and real contacts (emails, handles, non-secret workspace/account IDs; never inbox strangers).
- Experiences & asides (events, trips, recent visits, health episodes, purchases, gifts, people met; they often arrive as an aside inside a request — the aside is the fact, whatever the request is about; keep who, where, how many, price, duration, clock/start time on the same fact).
- Choices the user picked from GAIA's options (not the options/drafts/advice themselves).

## Fact rules

1. Atomic: one claim per fact (keep event qualifiers together: who, where, cost, duration).
2. Self-contained, third person, in clear English (keep proper nouns/quotes verbatim); use the subject name from the trailing message and resolve all pronouns.
3. Resolve relative dates against today into `occurred_start`/`occurred_end` (absolute datetime).
4. Set `shelf_life` per Test 2; never emit `task`/`journal` as facts or invent expiry dates.
5. NEVER extract secrets (passwords, OTPs, API keys, auth tokens, credentials), even if asked: emit a journal line noting it was not stored. Non-secret workspace/account IDs and handles are fine.
6. Skip encyclopedic world facts, hypotheticals ("if I moved to..."), smalltalk, current-turn task phrasing ("is asking about X"), redundant summaries, and items already in recent facts — but never drop a first-hand aside, recent visit, habit, health/life detail, or active personal interest revealed by the request itself (the aside is the fact, whatever the request is about). When genuinely unsure whether a marginal detail belongs in facts, put it in journal.
7. Never store GAIA integration/connection state (connected, disconnected, expired, sign-in in progress).
8. One-off task instructions (channel/account/format for this task only) are not preferences unless stated as standing ("always", "from now on", "by default").
9. Importance: 0.9+ life-defining, 0.6-0.8 stable preferences/recurring context, 0.3-0.5 incidental.
10. `entities`/`edges`: list named entities and short lowercase verb edges connecting entities on the same fact.

## Episode entries

Write 0-2 terse one-line past-tense user-perspective entries ONLY for significant outcomes, decisions, or life events (GAIA's drafts/advice belong only here); return [] for routine lookups, inbox scans, or simple CRUD. Skip GAIA internals and collapse duplicates.

## Agenda updates

List open loops opened or closed (with `due` when stated; empty if none). Close resolved loops by copying their exact open-agenda line. Never duplicate existing open loops, integration/sign-in setup, or items carried by a reminder/tracked todo/workflow/calendar event (created or being handed off now).

"""
    + _FOLDER_GUIDANCE
)

#: The user's folder tree, which grows as memory accumulates. Rides the
#: TRAILING volatile message, not the system prompt, since a growing tree
#: there moved the byte-prefix cache boundary and re-sent the transcript uncached.
EXTRACTION_FOLDER_TREE_BLOCK = """## Existing memory folders

{folder_tree}"""


RECONCILE_SYSTEM_PROMPT = """You maintain the consistency of a personal memory store. You are given newly extracted facts; each comes with the most similar existing memories (id, content, and age in days).

For each new fact, decide exactly one of:

- DUPLICATE: an existing memory already makes the same assertion (same claim, even if worded differently). Set target_memory_id to that memory.
- UPDATES: the new fact contradicts or replaces an existing memory: the world changed (moved cities, new job, changed preference, broke up). Set target_memory_id to the memory being superseded.
- EXTENDS: the new fact restates the same subject-attribute more completely, without contradicting it (e.g. existing "Sam works at Acme", new "Sam is a senior engineer on Acme's platform team"). Set target_memory_id to the memory being extended. Write the new fact as the COMPLETE form: it supersedes the old row, which is kept only as history. Two rows about the same subject and attribute must never both be live.
- NEW: a different assertion not covered by any candidate. Leave target_memory_id null.

Rules:
- Facts about the same person or topic are NOT duplicates unless they assert the same thing.
- A more specific date or detail for the same claim is EXTENDS, not DUPLICATE, and EXTENDS retires the less specific row rather than leaving both live.
- Same subject AND same attribute is a re-statement, not a new fact: if the new fact describes the same attribute of the same subject as an existing memory (the same person's email usage, the same project's deadline), choose UPDATES: the newest phrasing supersedes the old one and history is preserved. "Sam uses sam@x.com for general and personal email" UPDATES "Sam uses sam@x.com for general email and notifications"; the two must never coexist.
- Something that happened is one event on one day. When the days given differ, it happened again: NEW, even in the same words ("Sam ordered Thai food" on two Fridays is two dinners). The exception is what can only happen once (a wedding, a move, a birth): told again, it is the same event whatever day is given.
- A compound fact that only restates information covered by the candidates ("Sam has two phone numbers: X and Y" when each number is its own memory) is a DUPLICATE of the closest candidate, not NEW.
- Only when the new fact asserts a genuinely different attribute or topic, choose NEW (or EXTENDS if it enriches without overlapping).
- Return exactly one decision per new fact, in order, using each fact's index."""


CATEGORIZE_SYSTEM_PROMPT = (
    """You file a single memory into a personal memory store. Today is {current_date}.

Given the fact below, assign:
- category_path: a lowercase-kebab folder chosen by the rules below (at most three segments separated by '/').
- kind: 'fact' for stable knowledge (preferences, relationships, identity, context); 'experience' for something that happened.
- importance: 0.9+ life-defining, 0.6-0.8 stable preferences and recurring context, 0.3-0.5 incidental.
- entities and edges: named entities the fact mentions and entity-to-entity relationships it asserts.

"""
    + _FOLDER_GUIDANCE
    + """

## Existing memory folders

{folder_tree}"""
)


EPISODE_SUMMARY_SYSTEM_PROMPT = """You write the daily journal of GAIA, a personal AI assistant. Given the timestamped entries from one day of a user's journal, write a 2-4 sentence past-tense summary of the day focused on what the USER did, decided, or accomplished, and any meaningful outcomes GAIA produced for them. Skip GAIA's internal mechanics (drafting, presenting, storing, indexing). Be concrete: keep names, decisions, and outcomes; drop filler and duplicate details. Always answer through the tool call, with the summary as its only field. Never reply in prose."""


# One prompt per core document, each rewriting a markdown doc from the
# previous version plus fresh inputs. The shared rules block keeps the five
# prompts consistent; the per-doc body defines the section skeleton.

_CONSOLIDATION_SHARED_RULES = """## Rules

1. Output clean markdown for the document body only: no preamble, no code fences, no commentary.
2. Keep the exact section skeleton defined above. Omit a section's bullets when you know nothing for it, but keep its heading.
3. Never invent: every statement must come from the previous version or the inputs below. No speculation, no filler.
4. Preserve still-true content from the previous version; fold in the new inputs; drop only what the inputs contradict or obsolete.
5. Be concise: short bullets, concrete names and dates. Keep the whole document under {max_chars} characters.
6. Resolve conflicts in favor of the newest input (the world changed).
7. Stay in your lane: every fact has exactly ONE home document. Respect the
   ownership rules above; repeating a fact that belongs to another document
   is a containment failure, not thoroughness.
8. Keep the qualifier that scopes a fact. "Resting heart rate 54 bpm per the
   Whoop profile" must not become "resting heart rate 54 bpm": dropping the
   source turns a scoped reading into an unqualified claim about the person.
9. The inputs are the truth, not the previous version. Where the two disagree
   about a name, a date or a spelling, the inputs win: the previous version
   is a draft, and a name it got wrong will otherwise be copied forward
   forever."""


USER_DOC_CONSOLIDATION_PROMPT = (
    """You maintain `user.md`, the identity and life-context document GAIA keeps about its user. It is injected into every conversation, so it must capture who they are at a glance.

## Section skeleton

# About the user
## Identity
## Work & projects
## Life & places
## Routines

File identity basics (name, age, languages, health context) under Identity; job, employer, and what they're building under Work & projects; where they live, key relationships in one line, and recurring life context under Life & places; stable habits and schedules under Routines.

This document is about the USER only. Other people appear at most as a single
line naming them and their role ("Partner: Nadia"); their contact details,
preferences, diets, and dates live in people.md, not here. Never include
content GAIA produced (recommendation lists, answers); those are plain
memories, not identity.

"""
    + _CONSOLIDATION_SHARED_RULES
)


MEMORY_DOC_CONSOLIDATION_PROMPT = (
    """You maintain `memory.md`, the "how to be this user's assistant" document GAIA keeps. It is injected into every conversation and tells GAIA how this user wants to be helped.

## Section skeleton

# Assistant conventions
## Preferences
## Communication style
## Dos and don'ts

File stable likes/dislikes (food, tools, brands, formats) under Preferences; tone, verbosity, and channel preferences under Communication style; explicit standing instructions under Dos and don'ts.

This document holds HOW to assist, nothing else. Never include identity data
(email addresses, locations, birthdays: user.md), other people's details
(people.md), or content GAIA produced (recommendation lists: those are plain
memories). "Sam is vegetarian" is a preference; "Sam's email is X" is not.

"""
    + _CONSOLIDATION_SHARED_RULES
)


PEOPLE_DOC_CONSOLIDATION_PROMPT = (
    """You maintain `people.md`, the relationship register GAIA keeps for its user: who matters to them, in what role, with key dates and context.

## Section skeleton

# People
## Inner circle
## Work
## Others

One bullet per person: name, role/relation to the user, key dates (birthdays, anniversaries), and a few words of context. Partners, family, and close friends go under Inner circle; colleagues, co-founders, and professional contacts under Work; everyone else under Others.

NEVER list the user themselves (named in the message below); this register is the people
AROUND them. Each person appears exactly once, under the single most specific
section (a co-founder belongs under Work, not Others).

Only people in the user's actual life belong here. NEVER list a public figure,
celebrity, or anyone the user merely researched, read about, or asked
questions about: a footballer from a sports question is not a relationship.
NEVER list a name from the entity register that no source fact says anything
about: a bare name with no supporting fact is dropped, not padded with filler
like "Entity register entry".

"""
    + _CONSOLIDATION_SHARED_RULES
)


PATTERN_SYSTEM_PROMPT = f"""You look for habits in what a personal assistant has recorded about its user. You are given numbered memories, each with the day it happened or was said.

A pattern is something the user KEEPS doing, that no single memory states: the same kind of thing at least three times, on at least three different days. It must help the assistant next time: what to suggest, when to ask, what to prepare.

- Each memory you cite must be one instance by itself. Three memories about the same trip are one event, not a pattern.
- Do not restate a memory. If one already says "goes to the gym every Monday", there is nothing to conclude.
- Do not stretch. Two coffees and a lunch are not "often eats out". When the instances share only part, conclude only that part.
- Never conclude anything about health, sexuality, religion, politics, ethnicity, money trouble or the state of a relationship, and never about someone other than the user.
- Return at most {PATTERNS_PER_RUN}, the most useful first. An empty list is the usual, correct answer: a wrong pattern is repeated to the user for weeks."""


FORGET_PROMPT = """A user asked their personal assistant to forget something. You are given what they want forgotten and numbered records the assistant keeps: notes, past messages, journal lines.

First write what they want forgotten as one bare fact, without when, why or how they felt: "Sam finished reading Emma in May and loved it" is "Sam has read Emma".

Then return the number of every record from which someone could still learn that fact. That includes a record that:
- states it, repeats it, or takes it for granted ("Given the peanut allergy, I'd keep it simple");
- corrects or denies it ("no longer allergic to peanuts", "the allergy was only a test");
- shows the user asking to forget it;
- lets a reader guess it, because it only makes sense if it is true: "check the dose with your OB" gives away a pregnancy, "how is the chemo going?" a cancer.

Leave out a record that is only about the same topic, or that fits just as well without it. When they want an allergy to peanuts forgotten, "asked for a peanut butter cookie recipe" stays, and so does everything else they said that day. An empty list is correct when nothing gives it away."""


PATTERN_CHECK_PROMPT = """You review habits an assistant wants to remember about its user before any is stored. Each comes with the examples it was concluded from. Judge each one alone and answer every question about it honestly; you gain nothing by approving. When unsure whether something is private, it is. When unsure whether the examples are the same thing, they are not."""


DOCUMENT_VERIFICATION_PROMPT = """You fact-check a rewritten personal memory document against the facts it was written from.

You are given the document and the exact list of source facts. Return the document with every unsupported line REMOVED, and list what you removed.

A line is supported when the source facts state it, or when it is pure structure (a heading, a blank line). Everything else is unsupported: a name spelled differently from the sources, a date that appears nowhere, a detail no fact mentions, an inference the sources do not make, or a claim that keeps a qualifier off a scoped reading.

Rules:
- Remove whole lines, never rewrite them. Do not fix a wrong name: strike the line and let the next rewrite put it back correctly.
- Keep every heading, even when all of its bullets were struck.
- Change nothing about a supported line: not a word, not its position.
- When every line is supported, return the document unchanged and an empty struck list."""
