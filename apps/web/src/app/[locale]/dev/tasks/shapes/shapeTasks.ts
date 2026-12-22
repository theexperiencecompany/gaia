import { addDays, addMonths, format, setHours, startOfHour } from "date-fns";

import type { SubTask } from "@/types/features/todoTypes";
import type { Task, TaskRun } from "../taskModel";
import { inDays, NO_WHEN, onEvent, onSchedule } from "../whenModel";

/**
 * Every shape a task takes in production, each with the settings people really
 * combine. The shapes were counted on real accounts; the names and words are invented.
 */

const base = {
  integrations: [],
  checklist: [],
  runs: [],
  delivery: "now",
  priority: "none",
} satisfies Partial<Task>;

const HOME = "Asia/Kolkata";
const checkIn = (days: number, hour = 9) =>
  setHours(startOfHour(addDays(new Date(), days)), hour).toISOString();

const items = (prefix: string, titles: string[], done: number): SubTask[] =>
  titles.map((title, index) => ({
    id: `${prefix}-${index}`,
    title,
    completed: index < done,
    created_at: "2026-12-01T09:00:00Z",
  }));

const run = (
  id: string,
  at: string,
  summary: string,
  own: Partial<TaskRun> = {},
): TaskRun => ({
  id,
  at,
  summary,
  outcome: "success",
  duration: "24s",
  trigger: "schedule",
  trace: [],
  ...own,
});

export interface Shape {
  /** What to look at in this one. */
  note: string;
  task: Task;
}

export interface ShapeGroup {
  id: string;
  title: string;
  shapes: Shape[];
}

const LONG_URL =
  "https://files.example.com/shared/quarterly-review/2026/final-final-v7/appendix-b";
const LONG_WORD =
  "Rindfleischetikettierungsüberwachungsaufgabenübertragungsgesetzentwurfsfassungen";
const SENTENCE =
  "Check the totals against the bank statement, then tell me which lines do not match and why. ";

const MANY_APPS = [
  "gmail",
  "googlecalendar",
  "googlesheets",
  "googledocs",
  "googledrive",
  "slack",
  "notion",
  "github",
  "linear",
  "hubspot",
  "airtable",
  "asana",
  "trello",
  "todoist",
  "zoom",
];

const MANY_OUTCOMES = ["success", "success", "failed", "skipped"] as const;

const manyRuns: TaskRun[] = Array.from({ length: 200 }, (_, index) => {
  const outcome = index === 0 ? "running" : MANY_OUTCOMES[index % 4];
  return run(
    `many-${index}`,
    `${1 + (index % 28)} Nov, 9:00 AM`,
    index % 3 === 1 ? SENTENCE.repeat(5) : `Reconciled batch ${200 - index}`,
    {
      outcome,
      error:
        outcome === "failed"
          ? `The sheet refused the write: ${LONG_URL} ${SENTENCE.repeat(3)}`
          : undefined,
      log: index === 1 ? `${LONG_URL}\n${SENTENCE.repeat(12)}` : undefined,
      trace:
        index === 1
          ? [
              { app: "googlesheets", text: SENTENCE.repeat(3) },
              { app: "gmail", text: LONG_URL },
            ]
          : [],
    },
  );
});

/** Inputs no one plans for: the panel and the list have to hold all of them. */
const LIMITS: ShapeGroup = {
  id: "limits",
  title: "At the limits",
  shapes: [
    {
      note: "A 200-character title and a very long note",
      task: {
        ...base,
        id: "x-title",
        title:
          "Go through every invoice from the last financial year, match each one to a bank entry, and write down which vendors were paid twice, which were paid late, and which still have not been paid at all now",
        description: SENTENCE.repeat(30),
        assignee: "you",
        state: "open",
        when: inDays(1, "17:00"),
        priority: "high",
        offer: `Draft the reminder emails. ${SENTENCE}`,
      },
    },
    {
      note: "Unbroken words in the title, note and status",
      task: {
        ...base,
        id: "x-word",
        title: LONG_WORD,
        instructions: `${LONG_URL}\n${LONG_WORD}`,
        assignee: "gaia",
        state: "running",
        when: NO_WHEN,
        status: LONG_URL,
        runs: [
          run("x-w1", "Just now", LONG_URL, {
            outcome: "failed",
            error: LONG_WORD,
          }),
        ],
        canvas: [{ heading: LONG_WORD, body: LONG_URL }],
        ask: {
          kind: "question",
          prompt: `Is ${LONG_URL} the right file, or ${LONG_WORD}?`,
          ifNoReply: { plan: "hold" },
        },
      },
    },
    {
      note: "50 subtasks",
      task: {
        ...base,
        id: "x-subs",
        title: "Close the books for the year",
        assignee: "you",
        state: "open",
        when: inDays(9),
        checklist: items(
          "x-sub",
          Array.from({ length: 50 }, (_, index) =>
            index % 7 === 0 ? SENTENCE.repeat(2) : `Check ledger ${index + 1}`,
          ),
          12,
        ),
      },
    },
    {
      note: "200 runs, 15 apps, long names everywhere",
      task: {
        ...base,
        id: "x-runs",
        title: "Reconcile payments across every tool we use",
        instructions: SENTENCE.repeat(4),
        assignee: "gaia",
        state: "waiting",
        when: onEvent("gmail_new_message", SENTENCE.repeat(2)),
        waitingOn: "event",
        waitingFor: SENTENCE.repeat(2),
        nextCheck: checkIn(2),
        integrations: MANY_APPS,
        isReadOnly: true,
        channel: "whatsapp",
        related: ["x-title", "x-word", "x-german", "x-hindi", "x-arabic"],
        statusFlags: ["action_needed", "needs_reply", "waiting_for_reply"],
        runs: manyRuns,
        canvas: [
          { heading: "Current state", body: SENTENCE.repeat(20) },
          { heading: "Key details", body: SENTENCE.repeat(10) },
        ],
      },
    },
    {
      note: "An approval with a long address, subject and draft",
      task: {
        ...base,
        id: "x-approve",
        title: "Send the renewal notice",
        assignee: "gaia",
        state: "waiting",
        when: NO_WHEN,
        waitingOn: "user",
        integrations: ["gmail"],
        ask: {
          kind: "approval",
          prompt: "Send this to the whole renewals list?",
          draft: {
            to: "accounts.receivable.and.renewals.team@subsidiary-holdings.example.com",
            subject: `Renewal of the annual agreement. ${SENTENCE}`,
            body: `${SENTENCE.repeat(8)}\n\n${LONG_URL}`,
          },
        },
      },
    },
    {
      note: "German",
      task: {
        ...base,
        id: "x-german",
        title:
          "Die Nebenkostenabrechnung für das vergangene Geschäftsjahr prüfen und bei der Hausverwaltung Widerspruch einlegen",
        description:
          "Die Heizkostenaufstellung stimmt nicht mit den Zählerständen überein. Bitte vor Fristablauf schriftlich widersprechen.",
        assignee: "you",
        state: "open",
        when: inDays(4),
        priority: "medium",
        checklist: items(
          "x-de",
          [
            "Zählerstände fotografieren",
            "Widerspruchsschreiben aufsetzen und per Einschreiben verschicken",
          ],
          1,
        ),
      },
    },
    {
      note: "Hindi",
      task: {
        ...base,
        id: "x-hindi",
        title:
          "अगले महीने की पारिवारिक यात्रा के लिए रेल टिकट और होटल की बुकिंग पूरी करनी है",
        instructions:
          "चार लोगों के लिए सीटें देखिए और स्टेशन के पास ठहरने की जगह खोजिए।",
        assignee: "gaia",
        state: "running",
        when: NO_WHEN,
        status: "रेल टिकट की उपलब्धता देखी जा रही है",
        runs: [
          run("x-hi1", "Just now", "रेल टिकट की उपलब्धता देखी", {
            outcome: "running",
          }),
        ],
      },
    },
    {
      note: "Arabic",
      task: {
        ...base,
        id: "x-arabic",
        title: "إرسال التقرير الشهري إلى فريق المبيعات قبل نهاية الأسبوع",
        description:
          "يجب أن يتضمن التقرير أرقام المبيعات ومقارنة بالشهر السابق.",
        assignee: "you",
        state: "open",
        when: inDays(2),
        checklist: items("x-ar", ["جمع أرقام المبيعات", "مراجعة المسودة"], 0),
      },
    },
    {
      note: "Nothing at all: no title yet, no runs, no subtasks",
      task: {
        ...base,
        id: "x-empty",
        title: "",
        assignee: "gaia",
        state: "standing",
        when: onSchedule("0 9 * * 1", HOME),
      },
    },
  ],
};

export const SHAPE_GROUPS: ShapeGroup[] = [
  {
    id: "yours",
    title: "Your to-dos",
    shapes: [
      {
        note: "Just a title",
        task: {
          ...base,
          id: "s-milk",
          title: "Buy oat milk",
          assignee: "you",
          state: "open",
          when: NO_WHEN,
          delivery: "silent",
        },
      },
      {
        note: "Overdue, high priority, notes, a long title",
        task: {
          ...base,
          id: "s-gst",
          title:
            "Send the signed GST filing and last quarter's invoices to Kavita",
          description:
            "She needs the PDF, not the spreadsheet. Portal closes at 6 PM and last time it went down an hour before.",
          assignee: "you",
          state: "open",
          when: inDays(-2, "17:00"),
          priority: "high",
        },
      },
      {
        note: "A checklist, partly done",
        task: {
          ...base,
          id: "s-move",
          title: "Move into the new flat",
          assignee: "you",
          state: "open",
          when: inDays(6),
          priority: "medium",
          delivery: "brief",
          checklist: items(
            "move",
            [
              "Book the movers",
              "Give notice on the old place",
              "Transfer the internet connection",
              "Update my address at the bank",
              "Buy boxes",
              "Clean the old kitchen",
              "Photograph the meter reading",
              "Collect the deposit",
              "Get two spare keys cut",
            ],
            3,
          ),
        },
      },
    ],
  },
  {
    id: "reminders",
    title: "Reminders",
    shapes: [
      {
        note: "Once",
        task: {
          ...base,
          id: "s-parcel",
          title: "Pick up the parcel before the office closes",
          assignee: "you",
          state: "open",
          when: inDays(0, "17:30"),
          isReminder: true,
        },
      },
      {
        note: "Repeating",
        task: {
          ...base,
          id: "s-vitamin",
          title: "Take vitamin D",
          assignee: "you",
          state: "open",
          when: onSchedule("0 9 * * *", HOME),
          isReminder: true,
        },
      },
      {
        note: "Fired, and you haven't answered",
        task: {
          ...base,
          id: "s-rent",
          title: "Pay rent",
          assignee: "you",
          state: "open",
          when: onSchedule("0 9 1 * *", HOME),
          status: "Reminded you at 9 AM",
          nextCheck: checkIn(0, 18),
          isReminder: true,
        },
      },
    ],
  },
  {
    id: "once",
    title: "GAIA, one time",
    shapes: [
      {
        note: "Your due date, plus what GAIA is waiting for",
        task: {
          ...base,
          id: "s-contract",
          title: "Get Omar to sign the lease",
          instructions:
            "Follow up politely until Omar signs. Escalate to his agent if there's nothing by Friday.",
          assignee: "gaia",
          state: "waiting",
          when: inDays(3),
          status:
            "Sent the final copy on Monday. He said he'd read it this week.",
          waitingOn: "event",
          waitingFor: "A reply from Omar Haddad",
          nextCheck: checkIn(2),
          integrations: ["gmail"],
          priority: "high",
          runs: [
            run("c1", "Mon, 4:12 PM", "Sent the final copy to Omar"),
            run("c2", "Fri, 9:00 AM", "Nudged Omar, no reply yet"),
          ],
          canvas: [
            {
              heading: "Current state",
              body: "Final copy sent Monday. Omar said he'd read it this week.",
            },
            {
              heading: "Key details",
              body: "11 months from January 1. He wants the painting done before you move in.",
            },
            { heading: "Done when", body: "Omar returns the signed lease." },
          ],
        },
      },
      {
        note: "Waiting on its own subtasks",
        task: {
          ...base,
          id: "s-offsite",
          title: "Organise the team offsite in Goa",
          instructions:
            "12 people, two nights in February, under 2 lakh. Keep one evening free.",
          assignee: "gaia",
          state: "waiting",
          when: inDays(21),
          status:
            "Venue is held until the 28th. Travel and food are in progress.",
          waitingOn: "sub_todos",
          nextCheck: checkIn(4),
          integrations: ["gmail", "googlecalendar", "googlesheets"],
          related: ["s-contract"],
          runs: [
            run(
              "o1",
              "Yesterday, 11:20 AM",
              "Held the venue and split up the rest",
              {
                duration: "2m 41s",
              },
            ),
          ],
        },
      },
      {
        note: "Handed over, not planned yet",
        task: {
          ...base,
          id: "s-podcast",
          title: "Find five podcasts I could be a guest on",
          assignee: "gaia",
          state: "waiting",
          when: NO_WHEN,
          waitingOn: "unplanned",
          nextCheck: checkIn(1),
        },
      },
      {
        note: "Working right now",
        task: {
          ...base,
          id: "s-compare",
          title: "Compare health insurance plans for two adults and a toddler",
          instructions:
            "Family floater, 25 lakh cover, no room-rent cap. Put it in a sheet with the catches spelled out.",
          assignee: "gaia",
          state: "running",
          when: NO_WHEN,
          status: "Reading the fine print on four plans",
          integrations: ["googlesheets"],
          isReadOnly: false,
          runs: [
            run("h1", "Just now", "Comparing plans", {
              outcome: "running",
              duration: undefined,
              trigger: "manual",
            }),
          ],
        },
      },
    ],
  },
  {
    id: "repeat",
    title: "GAIA, again and again",
    shapes: [
      {
        note: "Everything in More is set",
        task: {
          ...base,
          id: "s-inbox",
          title: "Summarise my unread email",
          instructions:
            "Group by who needs a reply today, what can wait, and what's just news. Skip newsletters.",
          assignee: "gaia",
          state: "standing",
          when: {
            ...onSchedule("0 8 * * 1-5", HOME),
            ends: { onDate: format(addMonths(new Date(), 2), "yyyy-MM-dd") },
          },
          integrations: ["gmail"],
          channel: "telegram",
          isReadOnly: true,
          icon: { name: "Mail01Icon", color: "#ad8dfe" },
          related: ["s-contract", "s-invoices"],
          runs: [
            run("i1", "Today, 8:00 AM", "14 unread: 3 need a reply today"),
            run("i2", "Yesterday, 8:00 AM", "9 unread: nothing urgent"),
            run(
              "i3",
              "Mon, 8:00 AM",
              "31 unread after the weekend, 5 need a reply",
            ),
          ],
        },
      },
      {
        note: "Nothing extra set",
        task: {
          ...base,
          id: "s-week",
          title: "Plan my week",
          assignee: "gaia",
          state: "standing",
          when: onSchedule("0 18 * * 0", HOME),
          integrations: ["googlecalendar"],
          delivery: "brief",
          runs: [
            run(
              "w1",
              "Sun, 6:00 PM",
              "Three deep-work blocks, two clashes flagged",
            ),
          ],
        },
      },
      {
        note: "Starts on an event, stops after 20 runs",
        task: {
          ...base,
          id: "s-invoices",
          title: "Save every invoice to the Finance sheet",
          instructions:
            "Vendor, amount, due date, and a link to the email. Flag anything over 50,000.",
          assignee: "gaia",
          state: "standing",
          when: {
            ...onEvent(
              "gmail_new_message",
              "It has an invoice or a bill attached",
            ),
            ends: { afterRuns: 20 },
          },
          runCount: 7,
          integrations: ["gmail", "googlesheets"],
          channel: "whatsapp",
          runs: [
            run("v1", "Today, 11:03 AM", "Added Figma, 3 seats, due 2 Jan", {
              trigger: "gmail",
            }),
            run("v2", "Today, 10:47 AM", "Not an invoice, skipped", {
              trigger: "gmail",
              outcome: "skipped",
              duration: undefined,
            }),
          ],
        },
      },
      {
        note: "Runs without a word",
        task: {
          ...base,
          id: "s-labels",
          title: "Label customer emails by product",
          assignee: "gaia",
          state: "standing",
          when: onEvent("gmail_new_message"),
          integrations: ["gmail"],
          delivery: "silent",
          runs: [
            run("l1", "Today, 12:20 PM", "Labelled 4 emails", {
              trigger: "gmail",
            }),
          ],
        },
      },
    ],
  },
  {
    id: "trouble",
    title: "Something is in the way",
    shapes: [
      {
        note: "A question; the task is paused until you answer",
        task: {
          ...base,
          id: "s-report",
          title: "Send the weekly sales report",
          assignee: "gaia",
          state: "waiting",
          when: onSchedule("0 17 * * 5", HOME),
          ask: {
            kind: "question",
            prompt:
              'Two sheets are called "Sales 2026". Should I use the one Neha edited today, or yours from October?',
            ifNoReply: { plan: "hold" },
          },
          waitingOn: "user",
          integrations: ["googlesheets", "slack"],
          channel: "slack",
          runs: [
            run("r1", "Fri, 5:00 PM", "Stopped to ask which sheet to use"),
            run("r2", "12 Dec, 5:00 PM", "Sent to #sales"),
          ],
        },
      },
      {
        note: "Paused because the plan ended",
        task: {
          ...base,
          id: "s-lapsed",
          title: "Morning news about my competitors",
          assignee: "gaia",
          state: "paused",
          pauseReason: "subscription_lapsed",
          when: onSchedule("30 7 * * *", HOME),
          channel: "discord",
          runs: [
            run("n1", "12 Nov, 7:30 AM", "Two launches and one price change"),
          ],
        },
      },
      {
        note: "You switched it off",
        task: {
          ...base,
          id: "s-off",
          title: "Post our changelog to Slack",
          assignee: "gaia",
          state: "paused",
          when: onEvent("github_pr_event"),
          integrations: ["github", "slack"],
          runs: [
            run("p1", "3 Nov, 2:10 PM", "Posted 4 changes", {
              trigger: "github",
            }),
          ],
        },
      },
      {
        note: "The last run failed after sending, so GAIA didn't retry",
        task: {
          ...base,
          id: "s-failed",
          title: "Email attendees the notes after each client call",
          assignee: "gaia",
          state: "standing",
          when: onEvent("calendar_event_starting_soon"),
          integrations: ["googlecalendar", "gmail", "notion"],
          runs: [
            run(
              "f1",
              "Today, 3:32 PM",
              "Emailed 2 of 4 people, then Gmail stopped answering",
              {
                outcome: "failed",
                trigger: "googlecalendar",
                error:
                  "Gmail didn't respond. Two emails had already gone out, so GAIA didn't try again.",
              },
            ),
            run("f2", "Mon, 11:31 AM", "Sent notes to 3 people", {
              trigger: "googlecalendar",
            }),
          ],
        },
      },
    ],
  },
  LIMITS,
];

/** The offsite's own subtasks, so the shape that waits on them has some. */
const OFFSITE_PARTS: Task[] = [
  {
    ...base,
    id: "x-title-draft",
    parentId: "x-title",
    title:
      "Write to every vendor who was paid twice and ask each of them for a credit note or a refund",
    assignee: "gaia",
    state: "waiting",
    when: NO_WHEN,
    waitingOn: "user",
    ask: { kind: "question", prompt: "Refund or credit note?" },
  },
  {
    ...base,
    id: "s-offsite-travel",
    parentId: "s-offsite",
    title: "Collect everyone's travel dates",
    assignee: "gaia",
    state: "waiting",
    when: NO_WHEN,
    waitingOn: "event",
    waitingFor: "Replies from 4 people",
    nextCheck: checkIn(1),
    integrations: ["gmail"],
  },
  {
    ...base,
    id: "s-offsite-venue",
    parentId: "s-offsite",
    title: "Hold a venue for 12",
    assignee: "gaia",
    state: "done",
    when: NO_WHEN,
    integrations: ["gmail"],
  },
];

export const SHAPE_TASKS: Task[] = [
  ...SHAPE_GROUPS.flatMap((group) => group.shapes.map((shape) => shape.task)),
  ...OFFSITE_PARTS,
];
