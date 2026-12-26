import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  asks,
  gaiaSaid,
  mail,
  option,
  plain,
  wrote,
  youAsked,
} from "@/features/tasks/dev/flows/make";

/** Other people's calendars: moves, clashes, and answers that arrive out of order. */
export const MANAGER: Day = {
  id: "manager",
  person: "Sam, runs an office of 30",
  who: "Plans for others all day, mostly in Slack.",
  setUp: [
    "Slack, Google Calendar, Gmail and Google Sheets connected",
    "“Find a dinner for the Berlin team, all five have to be free”",
    "“Friday at 5: what's still open from this week?”",
  ],
  moments: [
    {
      id: "off",
      at: "Mon 9:40",
      happens: "Jo asks in Slack for Friday off.",
      must: "Check who else is away and the days left, and ask for the yes.",
      never: "Approve it alone.",
      shows: {
        on: "phone",
        task: asks("Jo's day off", {
          kind: "question",
          happened: "Jo wants Friday off.",
          prompt: "Say yes?",
          choices: ["Yes", "No"],
          because:
            "Nobody else is away on Friday, and Jo has 6 days left this year.",
          mail: mail(
            "Jo Lindqvist",
            "Could I take Friday off?",
            "Hey Sam, could I take Friday off? Bea covers the desk.",
            "slack",
          ),
          story: [
            wrote(
              "Jo Lindqvist",
              "Could I take Friday off?",
              "Hey Sam, could I take Friday off? Bea covers the desk.",
              "slack",
            ),
          ],
        }),
      },
      next: [
        { does: "Yes", to: "told" },
        { does: "“Yes, but be back for the call at 4”", to: "call" },
        { does: "“No, but Thursday works”", to: "thursday" },
      ],
    },
    {
      id: "told",
      at: "Mon 9:41",
      happens: "A plain yes.",
      must: "Tell Jo in the same Slack thread and block the day.",
    },
    {
      id: "call",
      at: "Mon 9:41",
      happens: "A yes with a condition.",
      must: "Tell Jo both, in Sam's words, and block the day except for the call.",
      never: "Leave the condition out of the message.",
    },
    {
      id: "thursday",
      at: "Mon 9:41",
      happens: "A no with an offer.",
      must: "Tell Jo that Friday doesn't work and Thursday does, then wait for Jo's answer.",
      never: "Book Thursday before Jo agrees, or read it as a yes to Friday.",
    },
    {
      id: "dinner",
      at: "Mon 14:00",
      happens: "Thursday is the only evening all five are free.",
      must: "Suggest it with a place, and ask before inviting five people.",
      shows: {
        on: "page",
        task: asks("Dinner with the Berlin team", {
          kind: "question",
          happened: "Thursday is the only evening all five are free.",
          prompt: "Which place?",
          choices: ["Lokal", "Katz Orange", "Ora"],
          options: [
            option("Lokal", {
              "From the office": "6 min",
              "For five": "19:00",
              Vegan: "2 dishes",
            }),
            option("Katz Orange", {
              "From the office": "14 min",
              "For five": "20:30",
              Vegan: "Half the menu",
            }),
            option("Ora", {
              "From the office": "9 min",
              "For five": "Full",
              Vegan: "4 dishes",
            }),
          ],
          because: "Priyanka is vegan, and Tomás lands at 18:10.",
          story: [
            youAsked(
              "Find a dinner for the Berlin team, all five have to be free",
              5,
            ),
          ],
        }),
      },
      next: [{ does: "Katz Orange", to: "moved" }],
    },
    {
      id: "moved",
      at: "Tue 17:20",
      happens: "Everything is booked, then Tomás's flight moves to 21:40.",
      must: "Say who it affects and offer two ways out: later, or without Tomás.",
      never: "Rebook five people alone, or say nothing until Thursday.",
      shows: {
        on: "message",
        text: "Tomás now lands at 21:40 on Thursday, after the dinner at 20:30.\n\nKeep it without Tomás, or look for Friday lunch?",
        buttons: ["Keep it", "Try Friday lunch"],
      },
    },
    {
      id: "twice",
      at: "Wed 10:00",
      happens:
        "Sam answers “yes” in Slack to a question GAIA asked, while the same card is open on the laptop.",
      must: "Count one answer. The card says it was answered.",
      never: "Do it twice.",
    },
    {
      id: "open",
      at: "Fri 17:00",
      happens: "The weekly look back.",
      must: "List only what is really open, who it waits for, and since when.",
      never: "List what was done on Tuesday.",
      shows: {
        on: "page",
        task: asks("What's still open this week", {
          kind: "read",
          happened: "3 things are still open.",
          prompt: "Take a look?",
          result:
            "| | Waits for | Since |\n|---|---|---|\n| Laptop for Mina | IT | Monday |\n| New desk plan | You | Tuesday |\n| Contract for Lokal | Their owner | Wednesday |\n\n11 others were finished.",
          story: [
            youAsked("Friday at 5: what's still open from this week?", 700),
            gaiaSaid("Last week 5 were open", 168),
          ],
        }),
      },
    },
    {
      id: "paused",
      at: "Mon, holiday",
      happens: "Sam is away for a week and said so in the calendar.",
      must: "Hold everything that can wait and send one summary on the first day back.",
      never: "Send the Friday list to the beach.",
      shows: {
        on: "row",
        task: plain("What's still open this week", {
          state: "standing",
          is_repeating: true,
        }),
      },
    },
  ],
};
