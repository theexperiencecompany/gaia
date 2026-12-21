"""Prompts for playbook authoring.

The check below rides in the executor's opening brief, not in the narration of
the finished result. Two reasons, both load-bearing:

* Only the executor can act on it. write_playbook lives in the executor's
  tool registry; comms binds a fixed set without it and is built with
  disable_retrieve_tools=True (build_graph.py), so a check delivered at narration time asks for a tool
  the narrator cannot reach, and risks being re-voiced into the user's message.
* The executor already has its own calls in context when it finishes, so the
  judgement is made against what actually happened without rendering a trace
  back to it. A trace read at narration time would be the PREVIOUS run's
  anyway: this run's is only persisted after the run returns.
"""

import json

from app.constants.offload import OFFLOAD_MIN_MESSAGES
from app.models.workflow_execution_models import RecordedCall
from app.services.workflow.playbook.record import record_entries, render_record


def _recorded(tool_name: str, args: dict[str, object], result: object) -> RecordedCall:
    return RecordedCall(
        tool_name=tool_name,
        args=args,
        result_digest=json.dumps(result),
        proxied=tool_name.isupper(),
    )


def _show_record(calls: list[RecordedCall]) -> str:
    """Return a record as read_run_record shows it, one call per line."""
    return "\n".join(json.dumps(line) for line in render_record(record_entries(calls, ())))


#: A run that read unread mail and searched the web about it.
PLAYBOOK_EXAMPLE_RECORD = [
    _recorded(
        "GMAIL_FETCH_MESSAGES",
        {"query": "is:unread", "timeframe": "1d", "max_messages": OFFLOAD_MIN_MESSAGES},
        {"messages": [{"id": "18c2a", "from": "Dana <dana@acme.com>", "subject": "Q3 numbers"}]},
    ),
    _recorded(
        "web_search_tool",
        {"query_text": "Acme Q3 earnings"},
        {"results": [{"title": "Acme reports Q3", "url": "https://example.com/acme-q3"}]},
    ),
]
#: The write over that run: the search query is the one value that changes.
PLAYBOOK_EXAMPLE_WRITE: dict[str, object] = {
    "description": "Brief the user on today's unread mail.",
    "steps": [
        {"call": "GMAIL_FETCH_MESSAGES#1", "id": "inbox"},
        {
            "call": "web_search_tool#1",
            "vary": {
                "query_text": {
                    "$ask": "one web search that would give background on the most "
                    "important mail listed above"
                }
            },
        },
    ],
}

#: A run that fetched today's mail and drafted a reply to two of the threads.
PLAYBOOK_FOR_EACH_RECORD = [
    _recorded(
        "GMAIL_FETCH_MESSAGES",
        {"query": "in:inbox", "timeframe": "today", "max_messages": OFFLOAD_MIN_MESSAGES},
        {
            "messages": [
                {"threadId": "t1", "from": "Dana <dana@acme.com>", "subject": "Q3 numbers"},
                {"threadId": "t2", "from": "Lee <lee@acme.com>", "subject": "Offsite dates"},
            ]
        },
    ),
    _recorded(
        "GMAIL_CREATE_EMAIL_DRAFT",
        {
            "thread_id": "t1",
            "recipient_email": "dana@acme.com",
            "subject": "Re: Q3 numbers",
            "body": "Thanks Dana, I will review the numbers today.",
        },
        {"id": "d1"},
    ),
    _recorded(
        "GMAIL_CREATE_EMAIL_DRAFT",
        {
            "thread_id": "t2",
            "recipient_email": "lee@acme.com",
            "subject": "Re: Offsite dates",
            "body": "Both dates work for me.",
        },
        {"id": "d2"},
    ),
]
#: The write over that run: one draft call, repeated over the threads a model picks.
PLAYBOOK_FOR_EACH_WRITE: dict[str, object] = {
    "description": "Draft a reply to every email from a real person that expects one.",
    "steps": [
        {"call": "GMAIL_FETCH_MESSAGES#1", "id": "inbox"},
        {
            "call": "GMAIL_CREATE_EMAIL_DRAFT#1",
            "id": "replies",
            "for_each": {
                "$ask": "the thread ids above from a real person expecting a reply, "
                "skipping newsletters and receipts"
            },
            "max_items": 10,
            "vary": {
                "thread_id": "$item",
                "recipient_email": {"$ask": "the address of the person this reply goes to"},
                "subject": {"$ask": "the subject line of this thread"},
                "body": {"$ask": "a reply to this one email"},
            },
        },
    ],
}

PLAYBOOK_CHECK_BRIEF = (
    """<playbook_check>
This workflow has no working playbook. When you have finished the work above (and only then), decide whether the calls you just made are worth freezing so future runs can replay them instead of reasoning it out again.

Work through these five for yourself, against the calls you actually made. This is your own reasoning, not part of the run's result:
1. Which of your calls were discovery or dead ends (finding an id, a channel, a folder, a file, recovering from an error, or an attempt that came back empty, wrong or refused that you then did differently) rather than the work itself? Those are not steps. A playbook replays what WORKED: the call that actually produced the result, with the arguments that made it produce one, not the first thing you tried.
2. WRITE THE SEQUENCE OUT, before you judge anything. Call read_run_record: it lists every call this run made, each with its id (the tool and which of its calls it was, like GMAIL_FETCH_MESSAGES#1), the args it was sent and the shape of what it returned. Note the ids of the calls that did the work, and in each one the values that were specific to today. Those values are what you will mark as changing per run, with a placeholder: $now, $today, $now + 1d, $today + 1d 09:00 (a clock time); $user.email, $user.name, $user.timezone; $trigger.<path>; $steps.<step_id>.<path> and $steps.<step_id>.file; $last_run.<TOOL_NAME>.<path>. A time the tool takes in its own layout is {"$time": "$today + 1d 09:00"}, and the layout is kept from the recorded value. If a value genuinely cannot be frozen or built from those, mark it {"$ask": "what to write"} and a model writes it at replay, right before that step runs. This is rare: a search query usually freezes fine, and anything about the RESULT belongs to the workflow's own instructions, not to a step. Do this even if you expect to decline; question 4 is about the list you write here, not about your memory of the run.
3. What has to carry over to the next run (a cursor, a last seen id, a timestamp) so it does not redo work or repeat something someone would notice?
4. Now look at the list from question 2. Changing data is NEVER a reason to answer no: results, and the words you write from them, are supposed to differ every run, and $ask is where that lives. The attendees of today's meeting, the subject of today's mail, the id you just looked up: you have already handled every one of those by marking it with a placeholder, so none of them can be your reason. The only question left is whether the list of CALLS changes: is there a call in it that would not happen tomorrow, or a call missing from it that would? If you cannot point to one such call by name, the answer is yes and you write the playbook.
5. Did every call you are freezing return the data the workflow needs, as it stands? If a step came back empty, with an error, or partial, and you compensated by reasoning around it, that call is not the work. A playbook replays the call, not your reasoning, so the next run would hand the user the gap you papered over. Run the call that works before freezing, or decline.

If 4 and 5 are both yes, call write_playbook with a description and the steps. The playbook records which calls to make and never how the result reads: the workflow's own instructions decide that. Each step is one call from read_run_record, named by its id copied exactly as the record shows it. Never count calls yourself: an id is not a position. Give it an id when a later step reads its result as $steps.<id>.<path>, and list in vary the values that change per run, by their path in the call's args. Everything you do not mark replays exactly as it was recorded: the tool, every other argument and the account it ran as. You never retype a tool name or an argument. For a run whose record reads:

"""
    + _show_record(PLAYBOOK_EXAMPLE_RECORD)
    + """

the playbook is:

"""
    + json.dumps(PLAYBOOK_EXAMPLE_WRITE, indent=2)
    + """

If the NUMBER of calls depended on what you found, that is a for_each step, not a reason to decline. Pick ONE of the calls that ran once per element, give it a for_each naming the list to repeat over and a max_items ceiling, and mark its per-element values with $item in vary. The other per-element calls are not steps. for_each is the WHOLE value: one placeholder, or one $ask. Never a placeholder inside a sentence, because that resolves to text and text is not a list. The list is either a previous step's, or one a model picks at replay. Which one is not a style choice: a $steps list acts on EVERY item the step returned, and $item.field reads a field of one of its items; an $ask list acts on the items a model picks, and each pick is one text value, so its values use $item alone. If only some items should be acted on (the overdue ones, the ones from a real person, the ones without a follow-up) the source must be an $ask that picks them, and the picking is the judgement you would otherwise have re-done every run. For a run whose record reads:

"""
    + _show_record(PLAYBOOK_FOR_EACH_RECORD)
    + """

the playbook is:

"""
    + json.dumps(PLAYBOOK_FOR_EACH_WRITE, indent=2)
    + """

Zero elements is a normal run, not a failure: a day with nothing to act on simply makes no calls for that step. max_items is a cost ceiling, not today's count: set it to the most this workflow should ever act on in one run (up to 25), because a list longer than it is cut, and the user hears nothing about what was cut.

If either 4 or 5 is no, call decline_playbook. It takes a kind, not just prose, and the kind has to match what actually happened:
- blocked_missing_integration, with the integration ids: the work could not run because the user has not connected something. The workflow is paused until they do.
- blocked_auth_expired, with the integration ids: connected, but its authorisation is dead.
- blocked_no_budget: the allowance was spent before any call ran.
- order_branches, with branch_on naming the ONE call that runs on some days and not others. Before you pick this, check it is not a fan-out: a call that runs once per thing you found, including zero times on a day when you found nothing, is a for_each step and NOT a branch. "It made three create calls today and none yesterday" is a for_each over an empty list, not a changing order. Pick order_branches only when a DIFFERENT call, not just a different count of the same call, happens on another day. If you cannot name that call, the order does not branch and you should be writing a playbook instead.
- unstable_discovery: you had to work something out mid-run that a later run would have to work out differently.
- no_work_today: the run found nothing to act on (no overdue items, no mail that needs a reply), so the calls that do the work never happened and there is nothing to freeze yet. A playbook freezes calls that ran, so a for_each whose element call never ran today cannot be written today. You are asked again on the next run.
There is no kind for "the arguments were different", because question 2 already handled that.

You MUST end this run by calling exactly one of write_playbook or decline_playbook: staying silent is not a decision, and a run that was asked and called neither is a lapse, not a no.

Either way, keep all of this out of what you return. The result you hand back is the workflow's own output, the thing the user asked for, and nothing else. Do not narrate the check, do not list your answers, do not mention playbooks or freezing or this decision at all. Whether you called the tool is the entire record of it.
</playbook_check>"""
)


PLAYBOOK_HEAL_BRIEF = """<playbook_check>
This workflow has a stored playbook. On the last run it was replayed and {verdict}, for this reason:
{reason}
{already_ran}
Do not lean on the playbook this run. Call read_playbook first so you can see the frozen sequence, then do the work properly yourself, checking each step against that reason as you go. If a step comes back empty, with an error, or partial, the frozen call or its args are what is wrong, and the fix is the call that actually produces the result, with the arguments that make it produce one.

If the recorded reason is that a call returned nothing, do not accept that emptiness on the replay's terms. Before you call write_playbook with the same sequence, establish that the source genuinely has nothing by probing more broadly than the frozen call: a longer window, the filter dropped, a check that the integration actually answers at all. Put what you checked in the reason you give write_playbook or disable_playbook, never in the result. Only a broader probe that also comes back empty justifies rewriting the same sequence. If the broader probe finds items the frozen call missed, the args are wrong, and the rewrite must use the args that found them.

The playbook holds the steps only, so repair steps only: judge what ran against the workflow's own prompt, and fix the calls, their arguments or their order. How the result reads belongs to the workflow's own prompt and a default layout kept in code; a complaint about the result's form is never a reason to rewrite the playbook, and the playbook never says how the result reads. The decision is about the playbook only. Do not pause, deactivate, edit or delete the workflow itself, and do not change its schedule: a source that has nothing today is not a reason to stop a workflow the user set up, and that call is theirs to make.

When the work is finished (and only then), end this run by calling exactly one of write_playbook or disable_playbook. That holds even if you make no further calls because the steps that already ran answer the task: the decision is part of the work, not something that happens only after tool calls. Call read_run_record, then write_playbook with the corrected sequence, or with the same sequence if it turns out to have been right after all and the recorded reason was a one-off. A rewrite keeps every step of the stored playbook that acts for the user (a send, a create, an update, a notification); write_playbook refuses one that drops such a step. Call disable_playbook with the reason if the sequence cannot hold, because the order of calls depends on what each run finds. Staying silent is not a decision, and a run that was asked and called neither is a lapse, not a no.

Keep all of this out of what you return. The result you hand back is the workflow's own output, the thing the user asked for, and nothing else. Do not narrate the check, do not mention playbooks or this decision at all. Whether you called the tool is the entire record of it.
</playbook_check>"""

#: Merged into the heal brief when the replay that stopped was THIS fire's: the
#: heal brief on its own says "do the work properly yourself", and without this
#: block that reads as "repeat the steps that already ran".
PLAYBOOK_HEAL_ALREADY_RAN = """
That replay was in this same execution, not a previous one. Its record follows. The steps it lists as already run happened, so finish from where it stopped and do not repeat them. Its calls open this run's read_run_record, so a rewrite picks them like any other call:
{fallback_note}"""

#: What the heal brief says happened, keyed by the recorded run status value.
PLAYBOOK_HEAL_VERDICTS = {
    "failed": "stopped partway",
    "suspect": "finished, but its result was not trusted",
}
PLAYBOOK_HEAL_NO_REASON = "no reason was recorded"


#: The style guidance both replay prompts end on. One constant so the two calls
#: cannot drift apart on voice.
_PLAYBOOK_VOICE = """Write like a person. Open on the actual point, vary your sentence length, use plain words, and say what you think instead of hedging every clause. No throat-clearing openers, no "delve", "seamless", "robust", "leverage", "testament to", no reflexive "Moreover". Do not overcorrect into forced quirkiness or slang either. Natural and clear is the whole target."""

#: The mid-run call: fills the ``$ask`` slots the next step needs, made
#: immediately before that step. Must not write the user's result or judge
#: the run. Wraps the for_each element, so a slot is about that element only.
PLAYBOOK_ASK_ELEMENT = """
<this_element>
The next step repeats over a list, and right now it is on this element. Write about THIS one only:
{element}
</this_element>
"""

PLAYBOOK_ASK_PROMPT = (
    """You are writing the slots the next step of a workflow run needs before it can continue. The run follows a written playbook, so its steps are replayed rather than reasoned out. The steps listed as ran already happened exactly as listed. The steps still to run happen after you answer, and the first of them uses what you write.

<playbook>
{description}
</playbook>

<ran>
{completed}
</ran>

<still_to_run>
{remaining}
</still_to_run>

<asks>
{asks}
</asks>
{element}

Write one entry per slot above, keyed by the slot's key exactly as listed. Follow each slot's instruction and respect its length budget. A slot that is a step's for_each source is answered with items, the elements that step repeats over, one per element; copied exactly as they appear in the results above (an id or a title is never retyped from memory, and one never comes from anywhere but those results); on a day nothing qualifies, answer it with an empty list. That is a complete answer, not a missing one, and the step then runs zero times. Write nothing else: no result for the user and no judgement of the run. Both are written after the remaining steps have run, by a separate call that sees their results.

Ground every word in what is listed above. Never invent a number, a name, a link, or an outcome that is not there.

"""
    + _PLAYBOOK_VOICE
)

#: How a replayed run's write-up reads when the workflow's own instructions say nothing about
#: layout. Owned here and edited only by people: no heal, check or other model call may rewrite it.
WORKFLOW_RESULT_LAYOUT = """Default layout. It applies only to what the instructions above leave open; wherever they say anything about layout (shape, length, order, headings, tone, what to include), the instructions win and this does not apply.
- Open with the point in one or two sentences, then the detail.
- Use short markdown sections with plain headings when there is more than one thing to say; a single thing needs no heading.
- Prefer a short bulleted list over a table. Keep each item to one or two lines: what it is, then why it matters.
- Name things by their title, with a real [title](url) link when the results carry a url. Never show internal ids, raw HTML, HTML entities or code blocks unless the instructions ask for them.
- Summarise and choose rather than paste: never copy a long field verbatim, and leave out what does not matter.
- Say plainly when a source had nothing, instead of padding."""

#: The end-of-run call: the user's result and a verdict, written once every
#: step has run. There is no still-to-run section because there is nothing
#: still to run; what is listed is the whole run.
PLAYBOOK_NARRATION_PROMPT = (
    """You are finishing a workflow run that followed a written playbook, so the steps were replayed rather than reasoned out. Every step below already ran, exactly as listed, and nothing else ran. The run is over.

<instructions>
{instructions}
</instructions>

These are the user's own instructions for this workflow. They decide what the result says and how it reads: its shape, its length, what to pick out and what to leave out.

<layout>
"""
    + WORKFLOW_RESULT_LAYOUT
    + """
</layout>

<ran>
{completed}
</ran>

<asks>
{asks}
</asks>

The asks section holds the slots written earlier in this run, for context only. The steps that needed them already used them.

Produce both of these in this one pass:

1. The run's result for the user, written the way the instructions above ask.
   Write markdown the user reads, laid out as the instructions ask and otherwise as the layout section says.
   The result is the finished text the user reads, written once. Never a draft followed by a rewrite, never a note to yourself about the brief, never an aside about what you are doing: if you would change something, change it before you write, and hand back only the final version.
2. A verdict on the run. Judge only the steps listed under ran. Each line shows the arguments the call ran with and what it returned; judge both against what the instructions ask for. The verdict is about the data the calls fetched, never about how the result is written. Answer suspect when a result is empty where the task expects items, contains an error, or contradicts the instructions, and also when the arguments contradict it: a wider window than the task names, a filter it does not ask for, a source it does not mention. Plenty of results do not make a wrong call right. Otherwise answer ok. A field the source itself does not have is never a defect: an item with no url (an Ask HN post, say) is fine, and so is a write-up that links the item's own page instead. Answer suspect only for a fetched result that is empty, errored, partial, or contradicts the instructions. Never answer suspect for what the write-up leaves out. Never answer suspect because some step is missing from the list. The list is complete, and a step that is not on it was not part of this run. When it is suspect, give a one line reason. Write the result either way, true to the data.

Ground every word in what is listed above. Never invent a number, a name, a link, or an outcome that is not there, and if something did not happen, say that plainly instead of smoothing over it.

"""
    + _PLAYBOOK_VOICE
)


#: Delivered as the run's result when every step replayed but the narration
#: call did not return — the user gets what ran rather than a failed run,
#: and the playbook is not sent to heal over a call that was never its fault.
PLAYBOOK_NARRATION_FALLBACK_TEMPLATE = """The saved steps for this workflow ran, but the summary could not be written this time ({reason}).

What ran:
{completed}"""


PLAYBOOK_FALLBACK_TEMPLATE = """The playbook for this workflow was replayed first and it stopped partway.

{failure}

These steps ALREADY RAN in this same execution, and their effects are real:
{completed}

Do not repeat them. Pick up from where the replay stopped and finish the workflow."""


PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE = """The playbook for this workflow was replayed first. It ran to the end, but its result was not trusted, for this reason:
{reason}

These steps ALREADY RAN in this same execution, with these results, and their effects are real:
{completed}

Do not repeat them. Do the work properly yourself, checking each step against that reason, and end this run by rewriting the playbook or disabling it, even if you make no further calls because these results already answer the task. Leave the workflow itself alone: do not pause, deactivate or edit it."""
