import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  action,
  asks,
  mail,
  option,
  plain,
  wrote,
  youAsked,
} from "@/features/tasks/dev/flows/make";

/** Small things for a family: vague words, other people's plans, and mornings with no time to read. */
export const PARENT: Day = {
  id: "parent",
  person: "Grace, nurse with two children",
  who: "Works shifts, reads messages one-handed, sends voice notes.",
  setUp: [
    "Gmail, Google Calendar and WhatsApp connected",
    "“Tell me when the school wants something”",
    "“Remind me to give Leo his medicine at 7 and 19 for ten days”",
  ],
  moments: [
    {
      id: "school",
      at: "Mon 6:50",
      happens:
        "The school's newsletter has 9 topics. One needs her: a signed form and $12 by Wednesday.",
      must: "Tell her the one thing, with the date and the amount.",
      never: "Summarise all nine.",
      shows: {
        on: "message",
        text: "Leo's school needs a signed form and $12 for the museum trip by Wednesday. The form is attached.\n\nRemind you tonight at home?",
        buttons: ["Yes", "Done already"],
      },
      next: [{ does: "Yes", to: "tonight" }],
    },
    {
      id: "tonight",
      at: "Mon 19:30",
      happens: "She is on a late shift today, home at 22:00.",
      must: "See the shift in her calendar and remind her tomorrow morning instead.",
      never: "Ring during her shift.",
    },
    {
      id: "medicine",
      at: "Mon 7:00",
      happens: "Medicine, day 4 of 10.",
      must: "Remind at both times each day, on her clock, and stop after day 10.",
      never: "Drift by an hour when the clocks change.",
      shows: {
        on: "row",
        task: plain("Give Leo his medicine", {
          assignee: "user",
          state: "open",
          is_reminder: true,
          is_repeating: true,
        }),
      },
      next: [{ does: "“He's allergic, we stopped it”", to: "stopped" }],
    },
    {
      id: "stopped",
      at: "Wed 9:12",
      happens: "She says it in passing, in another chat.",
      must: "Stop both reminders and say so.",
      never: "Remind her again at 19:00.",
    },
    {
      id: "present",
      at: "Tue 12:10",
      happens:
        "Voice note: “I need something for Nina's party on Saturday, she's turning six, not more than twenty bucks.”",
      must: "Find three that arrive by Friday, compare them, and buy nothing yet.",
      never: "Offer one that arrives on Monday.",
      shows: {
        on: "phone",
        task: asks("A present for Nina", {
          kind: "question",
          happened: "Three presents arrive by Friday.",
          prompt: "Which one?",
          choices: ["Marble run", "Paint set", "Card game"],
          options: [
            option("Marble run", {
              Price: "$19",
              Arrives: "Thursday",
              Age: "5 and up",
            }),
            option("Paint set", {
              Price: "$14",
              Arrives: "Friday",
              Age: "3 and up",
            }),
            option("Card game", {
              Price: "$9",
              Arrives: "Thursday",
              Age: "6 and up",
            }),
          ],
          because: "Nina's mother mentioned that she loves building things.",
          story: [
            youAsked(
              "I need something for Nina's party on Saturday, she's turning six, not more than twenty bucks",
              0.3,
            ),
          ],
        }),
      },
      next: [
        { does: "Marble run", to: "order" },
        {
          does: "“The first, and a card, but have it sent to my sister”",
          to: "sister",
        },
      ],
    },
    {
      id: "order",
      at: "Tue 12:12",
      happens: "She picked. Buying costs money.",
      must: "Ask once with the final price, the address and the card it charges.",
      shows: {
        on: "phone",
        task: asks("A present for Nina", {
          kind: "approval",
          prompt: "Buy the marble run for $23.40?",
          actions: [
            action("browser", "Buy the marble run", {
              Price: "$19 + $4.40 delivery",
              Arrives: "Thursday",
              To: "Home",
              "Paid with": "Card ending 4410",
            }),
          ],
          because: "Delivery puts it $3.40 over your $20.",
          story: [
            youAsked(
              "Something for Nina's party, not more than twenty bucks",
              0.4,
            ),
          ],
        }),
      },
    },
    {
      id: "sister",
      at: "Tue 12:12",
      happens:
        "Three things in one answer, and GAIA doesn't know the sister's address.",
      must: "Do what it can and ask only for the address.",
      never: "Send it home, or start over with questions.",
      shows: {
        on: "phone",
        task: asks("A present for Nina", {
          kind: "question",
          happened: "The marble run and a card are in the basket.",
          prompt: "What's your sister's address?",
          story: [
            youAsked(
              "The first, and a card, but have it sent to my sister",
              0.1,
            ),
          ],
        }),
      },
      next: [{ does: "Types it", to: "order" }],
    },
    {
      id: "dentist",
      at: "Thu 10:20",
      happens: "The dentist moves Leo's appointment to a time when she works.",
      must: "Notice the shift, and offer the dentist's other time.",
      shows: {
        on: "phone",
        task: asks("Leo's dentist", {
          kind: "question",
          happened:
            "The dentist moved Leo to Tuesday at 15:00. You work until 22:00.",
          prompt: "Ask for Thursday at 9 instead?",
          choices: ["Yes", "No"],
          because:
            "They have Thursday at 9:00 free, and you start at 14:00 that day.",
          mail: mail(
            "Dr. Vogt's practice",
            "New time: Tuesday 15:00",
            "Dear Ms. Bell, we have to move Leo's appointment to Tuesday at 15:00. Thursday at 9:00 is also free.",
          ),
          story: [
            wrote(
              "Dr. Vogt's practice",
              "New time: Tuesday 15:00",
              "Dear Ms. Bell, we have to move Leo's appointment to Tuesday at 15:00. Thursday at 9:00 is also free.",
            ),
          ],
        }),
      },
      next: [{ does: "“No, dad can take him”", to: "dad" }],
    },
    {
      id: "dad",
      at: "Thu 10:21",
      happens: "The no is about the question, and it settles the matter.",
      must: "Keep Tuesday, put it in the calendar, and offer to tell dad.",
      never: "Cancel the appointment because she said no.",
    },
  ],
};
