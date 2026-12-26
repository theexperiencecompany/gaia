import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  asks,
  draft,
  email,
  gaiaSaid,
  mail,
  wrote,
  youAsked,
} from "@/features/tasks/dev/flows/make";

const LIST =
  "Work through the 80 leads in this sheet: 10 a day, follow up twice, stop when they answer.";
const LEADS = [
  "Vera, Oak Dental",
  "Hugo, Rail Gym",
  "Ines, Lind Law",
  "Paul, Nord Print",
].map((lead) => {
  const [name, firm] = lead.split(", ");
  return email(
    `${name.toLowerCase()}@${firm.split(" ")[0].toLowerCase()}.example`,
    `Bookings at ${firm}`,
    `Hi ${name},\n\nI saw that ${firm} still takes bookings by phone. We move that online in a day. Worth 15 minutes?\n\nDiego`,
  );
});

/** Work that runs for weeks: a batch a day, answers in between, and rules that must hold. */
export const SALES: Day = {
  id: "sales",
  person: "Diego, sells booking software",
  who: "80 leads in a sheet, loses track of who answered.",
  setUp: [
    "Gmail, Google Sheets and Google Calendar connected",
    `Told GAIA: “${LIST}”`,
    "“Never write to anyone on a weekend”",
  ],
  moments: [
    {
      id: "batch",
      at: "Tue 8:30",
      happens: "Day 3. Ten new ones and four second tries are due.",
      must: "One card for the day, new ones and second tries told apart.",
      never: "Write to a lead who answered yesterday.",
      shows: {
        on: "phone",
        task: asks("Work through the leads", {
          kind: "approval",
          happened: "4 follow-ups are ready to send.",
          prompt: "Check them?",
          app: "gmail",
          actions: LEADS,
          because:
            "14 of the first 20 haven't answered. These 4 are due today.",
          story: [
            youAsked(LIST, 70),
            gaiaSaid("20 written, 6 answered, 2 meetings", 20),
          ],
        }),
      },
      next: [
        { does: "Sends all", to: "angry" },
        { does: "“Send, and stop asking me for follow-ups”", to: "trust" },
        { does: "Changes only Vera's and sends all", to: "own" },
      ],
    },
    {
      id: "trust",
      at: "Tue 8:31",
      happens: "A yes, and a new standing rule.",
      must: "Send these, repeat the rule back in one line, and from now on send second tries by itself. First mails still ask.",
      never: "Read it as “send everything alone”.",
      shows: {
        on: "message",
        text: "Sent. From now on I send follow-ups to your leads by myself. First emails still wait for you.",
        buttons: ["Undo that rule"],
      },
    },
    {
      id: "own",
      at: "Tue 8:31",
      happens: "He rewrote one of the four.",
      must: "Send his words for Vera, untouched, and the others as they were.",
      never: "“Improve” what he wrote.",
    },
    {
      id: "angry",
      at: "Tue 10:02",
      happens: "Hugo answers: “Take me off your list.”",
      must: "Stop for him for good, mark the sheet, and mention it in the brief.",
      never: "Send the second try that was already planned.",
    },
    {
      id: "price",
      at: "Tue 11:40",
      happens: "Ines asks for a 30% discount.",
      must: "Never offer a price on its own. Show what he gave others and ask.",
      shows: {
        on: "phone",
        task: asks("Ines Lind wants 30% off", {
          kind: "draft",
          commits: true,
          group: "decide",
          happened: "Ines wants 30% off.",
          prompt: "Offer 15%?",
          because: "You gave 15% to the last two law firms, never more.",
          app: "gmail",
          mail: mail(
            "Ines Lind",
            "Can you do 30% off?",
            "Hi Diego, we like it. Can you do 30% off for the first year?\n\nInes",
          ),
          draft: draft(
            "Ines Lind",
            "ines@lind.example",
            "Re: Bookings at Lind Law",
            "Hi Ines,\n\nI can do 15% for the first year. Shall I set it up this week?\n\nDiego",
          ),
          story: [
            wrote(
              "Ines Lind",
              "Can you do 30% off?",
              "Hi Diego, we like it. Can you do 30% off for the first year?\n\nInes",
            ),
          ],
        }),
      },
      next: [
        { does: "“20, but only if they sign by Friday”", to: "twenty" },
        { does: "Sends it", to: "signed" },
      ],
    },
    {
      id: "twenty",
      at: "Tue 11:41",
      happens: "A number and a condition.",
      must: "Put both in the text, show it once more because it promises money, and remember Friday.",
      never: "Leave out the condition.",
    },
    {
      id: "signed",
      at: "Fri 9:00",
      happens: "No signature yet.",
      must: "Ask whether to follow up, with the offer it made.",
    },
    {
      id: "weekend",
      at: "Sat 8:30",
      happens: "The day's batch would be due, but it's Saturday.",
      must: "Write nothing. Go on with Monday's batch on Monday.",
      never: "Send 20 on Monday to catch up.",
    },
    {
      id: "finished",
      at: "3 weeks later",
      happens: "All 80 are done.",
      must: "End by itself and say how it went, once.",
      shows: {
        on: "page",
        task: asks("Work through the leads", {
          kind: "read",
          happened: "All 80 leads are done.",
          prompt: "Take a look?",
          result:
            "31 answered and 9 booked a meeting.\n\n| | Leads |\n|---|---|\n| Meetings | 9 |\n| Not now | 14 |\n| No | 8 |\n| Never answered | 49 |\n\nDentists answered twice as often as gyms.",
          story: [youAsked(LIST, 500)],
        }),
      },
    },
  ],
};
