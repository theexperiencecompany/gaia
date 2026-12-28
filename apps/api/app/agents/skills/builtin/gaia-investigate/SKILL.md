---
name: gaia-investigate
description: How to find out why something did or did not happen with GAIA. Read this when the user says something broke, never came, came twice, stopped, was slow, or asks why GAIA did or did not do something.
target: executor
---

# Finding out what happened

The user should get the true reason, not a likely one. Work in this order, and stop as soon as the
reason is proven.

## 1. What happened: `timeline`

Always first. It is written by code as things happen, so it outranks your memory and any chat.

1. Call `timeline` with no arguments. Is what they describe already under WENT WRONG, WAITING or GONE QUIET?
2. If not, narrow it: `on` with the name they used, `since` with when, `what` with the kind.
3. Open the entry with `entry` and read the chain. The cause is usually one or two steps up: a message
   that never came may be a run that was refused because an app's sign-in ended.

Read the results as they are:

| It says | It means |
|---|---|
| missed | It was due and nobody started it |
| died | It started and never ended |
| unconfirmed | It said it worked, and nothing shows it did. Do not tell the user it worked |
| refused | GAIA would not: the reason says what is missing |
| failed | The other side said no: its own code and words are there |
| nothing | It ran properly and had nothing to do. This is often the answer to "it never fires" |
| no entry at all | It never reached GAIA. For a chat app, their message did not arrive |

## 2. What was said and done: `read_chat`

When the timeline points at a chat, or the user means one: read that page, and open the tool call that
matters with `call`. Check what the call was given before you blame the service.

## 3. Why the code does that: `read_own_code`

Only when the reason is clear but the rule behind it is not ("why was it skipped?"), or when what
happened does not match how it should work. Ask with names from the timeline: its kinds and reasons are
words in the code (`never_queued`, `workflow.ran`), and so are error texts.

## 4. When the two do not match

If the code says X should have happened and the timeline says it did not, that is a bug in GAIA. Say so
plainly, without guessing at the cause. Offer to send it to the team, and put in the request what they
expected, what happened, when, and what you checked.

## What to tell the user

- The reason, what it means for them, and what fixes it, in two or three plain sentences.
- If only they can fix it (sign in again, change a card), give the link.
- If you fixed it, check the timeline again before you say so.
- If you could not find out, say what you checked. Never fill the gap with a guess.
- Never show ids, kinds, codes, function names or this method.
