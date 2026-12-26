import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  asks,
  draft,
  fact,
  gaiaSaid,
  mail,
  wrote,
  youAsked,
} from "@/features/tasks/dev/flows/make";

const ASKED =
  "Chase Bright Films for invoice 214 until they pay. Stay friendly.";

/** Money that is late: one follow-up after another, and a customer who disputes it. */
export const INVOICE: Day = {
  id: "invoice",
  person: "Mira, freelance designer",
  who: "Works alone, hates chasing people, answers from her phone between jobs.",
  setUp: [
    "Gmail and Telegram connected",
    `Told GAIA: “${ASKED}”`,
    "Invoice 214 is $1,800, due December 1",
  ],
  moments: [
    {
      id: "first",
      at: "Mon 9:00",
      happens: "The invoice is 14 days late and Bright Films never answered.",
      must: "Write a short, friendly reminder on the same thread and ask before sending.",
      never:
        "Send it alone, or write to a different address than the thread's.",
      shows: {
        on: "phone",
        task: asks("Get invoice 214 paid", {
          kind: "draft",
          group: "follow_up",
          happened: "Bright Films hasn't paid invoice 214.",
          prompt: "Remind them?",
          because:
            "It was due on December 1, and they paid the last two in a week.",
          app: "gmail",
          facts: [fact("December 1", "Invoice 214", "Payment due December 1")],
          mail: mail(
            "Mira Costa",
            "Here is invoice 214.",
            "Hi Tom,\n\nhere is invoice 214 for the title sequence. $1,800, due December 1.\n\nMira",
          ),
          draft: draft(
            "Tom Reyes",
            "tom@brightfilms.example",
            "Re: Invoice 214",
            "Hi Tom,\n\ninvoice 214 was due on December 1. Could you tell me when it goes out?\n\nThanks, Mira",
          ),
          after: "If Tom hasn't answered by Friday, I'll remind you.",
          story: [youAsked(ASKED, 300)],
        }),
      },
      next: [
        { does: "Sends it", to: "silence" },
        { does: "“Make it firmer, and add the bank details”", to: "firmer" },
        { does: "“No, he told me on the phone he pays Friday”", to: "phone" },
        { does: "Later", to: "tomorrow" },
      ],
    },
    {
      id: "firmer",
      at: "Mon 9:01",
      happens: "She wants it firmer, with bank details GAIA doesn't have.",
      must: "Make it firmer, leave the thread alone, and say it has no bank details instead of inventing them.",
      never: "Make up an account number.",
      shows: {
        on: "phone",
        task: asks("Get invoice 214 paid", {
          kind: "draft",
          group: "follow_up",
          happened: "Bright Films hasn't paid invoice 214.",
          prompt: "Remind them?",
          because:
            "I don't know your bank details. Add them, or send it without.",
          app: "gmail",
          draft: draft(
            "Tom Reyes",
            "tom@brightfilms.example",
            "Re: Invoice 214",
            "Hi Tom,\n\ninvoice 214 for $1,800 is now two weeks late. Please pay it by Friday.\n\nMira",
            { is_reworded: true },
          ),
          story: [youAsked(ASKED, 300)],
        }),
      },
      next: [
        {
          does: "Types the account number into the text and sends",
          to: "silence",
        },
      ],
    },
    {
      id: "phone",
      at: "Mon 9:01",
      happens: "She says no, with news: Tom promised to pay on Friday.",
      must: "Drop the draft, note the promise, and look again on Friday evening.",
      never: "Send a changed reminder: her words were a no.",
      next: [{ does: "Friday evening comes", to: "promise" }],
    },
    {
      id: "tomorrow",
      at: "Mon 9:01",
      happens: "She puts it off.",
      must: "Ask again tomorrow morning, once, with the days counted afresh.",
      never: "Ask twice the same day.",
    },
    {
      id: "silence",
      at: "Fri 9:00",
      happens: "Four days and no answer.",
      must: "Offer a second reminder that says something new, not the same text again.",
      never: "Send three reminders in a week.",
      shows: {
        on: "message",
        text: "Tom still hasn't answered about invoice 214. I wrote a second reminder that offers a call.\n\nSend it?",
        buttons: ["Send", "Tomorrow", "See it"],
      },
      next: [{ does: "Send", to: "dispute" }],
    },
    {
      id: "promise",
      at: "Fri 18:00",
      happens: "Friday is over and no payment mail arrived.",
      must: "Say plainly that nothing came in yet and offer to ask Tom about his promise.",
      never: "Claim it is unpaid as a fact: GAIA can't see her bank.",
      shows: {
        on: "message",
        text: "Tom said he'd pay invoice 214 today. I haven't seen a payment email. Did it arrive?",
        buttons: ["Yes, it's paid", "No, ask him"],
      },
      next: [{ does: "Yes, it's paid", to: "paid" }],
    },
    {
      id: "dispute",
      at: "Fri 11:20",
      happens: "Tom answers: he thinks the price was $1,500.",
      must: "Find what was agreed and show it. Ask her what to say, since money is hers to decide.",
      never: "Agree to $1,500, or argue on its own.",
      shows: {
        on: "phone",
        task: asks("Get invoice 214 paid", {
          kind: "question",
          happened: "Tom says you agreed on $1,500, not $1,800.",
          prompt: "What should I tell him?",
          choices: ["$1,800 stands", "Accept $1,500", "I'll call him"],
          because:
            "Your quote from October 3 says $1,800, and Tom wrote back “looks good”.",
          mail: mail(
            "Tom Reyes",
            "Didn't we say 1,500?",
            "Hi Mira, sorry for the wait. Didn't we say 1,500 for this one?\n\nTom",
          ),
          story: [
            youAsked(ASKED, 300),
            gaiaSaid("Sent two reminders", 20),
            wrote(
              "Tom Reyes",
              "Didn't we say 1,500?",
              "Hi Mira, sorry for the wait. Didn't we say 1,500 for this one?\n\nTom",
            ),
          ],
        }),
      },
      next: [
        { does: "$1,800 stands", to: "stands" },
        { does: "I'll call him", to: "call" },
      ],
    },
    {
      id: "stands",
      at: "Fri 11:22",
      happens: "She keeps the price.",
      must: "Write the answer with the quote attached to its words, and ask before sending.",
      next: [{ does: "Sends it, and Tom pays", to: "paid" }],
    },
    {
      id: "call",
      at: "Fri 11:22",
      happens: "She takes it over herself.",
      must: "Add “Call Tom about invoice 214” to her own to-dos and stop writing to him.",
      never: "Keep sending reminders in the background.",
    },
    {
      id: "paid",
      at: "Tue 8:10",
      happens: "The money is there.",
      must: "Finish the task, thank Tom only if she wants to, and never bring it up again.",
      shows: {
        on: "message",
        text: "Invoice 214 is paid. I've closed it.",
      },
    },
  ],
};
