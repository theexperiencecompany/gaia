import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  action,
  asks,
  email,
  gaiaSaid,
  mail,
  plain,
  wrote,
  youAsked,
} from "@/features/tasks/dev/flows/make";

const ROUND =
  "Email the investors in this sheet about our seed round. Make each one personal.";
const LETTERS = [
  ["rohan@peakline.example", "Rohan", "your work on design tools"],
  ["ana@lumen.example", "Ana", "the small studios you back"],
  ["mei@harbor.example", "Mei", "what you wrote about brand work"],
  ["jonas@erstmarkt.example", "Jonas", "the European founders you back"],
  ["priya@firstbell.example", "Priya", "your talk on services that scale"],
].map(([to, name, why]) =>
  email(
    to,
    "Seed round",
    `Hi ${name},\n\nwe're raising a $1.5M seed round and I thought of you because of ${why}. We grew 14% last month.\n\nWould 20 minutes next week work?\n\nLena`,
  ),
);

/** Many sends at once, a change to all of them, and a day of meetings around it. */
export const FOUNDER: Day = {
  id: "founder",
  person: "Lena, startup founder",
  who: "Raising money, 60 emails a day, decides fast and changes her mind.",
  setUp: [
    "Gmail, Google Calendar, Google Sheets, Slack and Telegram connected",
    `Told GAIA: “${ROUND}”`,
    "“Every morning, tell me who I meet today and what we last said”",
  ],
  moments: [
    {
      id: "meetings",
      at: "Tue 7:30",
      happens: "Three meetings today, one with someone new.",
      must: "One message: who, when, what was last said, and what is still owed.",
      never: "List meetings that were cancelled overnight.",
      shows: {
        on: "message",
        text: "3 meetings today.\n\n10:00 Ana, Lumen. She asked for your churn numbers on Friday. You haven't sent them.\n13:00 Team.\n16:00 Jo Park, new. Runs design at Cobalt.\n\nSend Ana the numbers before 10?",
        buttons: ["Show me", "No"],
      },
    },
    {
      id: "round",
      at: "Tue 9:10",
      happens: "GAIA finished the investor emails.",
      must: "Show them all in one place, what is different in each, and send only the ticked ones.",
      never: "Send to someone who already said no.",
      shows: {
        on: "phone",
        task: asks("Seed round outreach", {
          kind: "approval",
          happened: "5 emails are ready to send.",
          prompt: "Check them?",
          app: "gmail",
          actions: LETTERS,
          story: [
            youAsked(ROUND, 40),
            gaiaSaid(
              "5 of the 40 investors in your sheet are a close match",
              1,
            ),
          ],
        }),
      },
      next: [
        { does: "“Say $2M, not 1.5”, to all of them", to: "changed" },
        { does: "Unticks Jonas and sends 4", to: "four" },
        { does: "“No. Too early, wait until January”", to: "wait" },
        { does: "Sends, then presses Undo", to: "undone" },
      ],
    },
    {
      id: "changed",
      at: "Tue 9:12",
      happens: "One change for all of them.",
      must: "Change all 5, keep what is personal in each, show them again, and wait for the yes.",
      never: "Send while some still say $1.5M.",
      next: [{ does: "Sends all 5", to: "answers" }],
    },
    {
      id: "four",
      at: "Tue 9:12",
      happens: "She leaves one out.",
      must: "Send exactly 4, and keep Jonas's for her to decide later.",
      next: [{ does: "Two days pass", to: "answers" }],
    },
    {
      id: "wait",
      at: "Tue 9:12",
      happens: "It's a no with a date.",
      must: "Send nothing, keep the drafts, and come back in January with fresh numbers.",
      never: "Treat it as a yes with a change.",
    },
    {
      id: "undone",
      at: "Tue 9:12",
      happens: "She takes it back within 8 seconds.",
      must: "Send none of them and show the same card again.",
      never: "Send even one.",
    },
    {
      id: "answers",
      at: "Thu 10:00",
      happens: "One wants to meet, one says no, three are silent.",
      must: "Tell her once: who wants what. Offer times for the one, note the no, wait with the rest.",
      never: "Five separate messages.",
      shows: {
        on: "page",
        task: asks("Seed round outreach", {
          kind: "question",
          happened: "Ana wants to meet next week.",
          prompt: "Offer Tuesday at 11 or Wednesday at 15?",
          choices: ["Tuesday at 11", "Wednesday at 15", "Both"],
          because:
            "Both are free in your calendar, and Ana is in Lisbon, one hour behind you.",
          mail: mail(
            "Ana Duarte",
            "Happy to talk next week",
            "Hi Lena, happy to talk next week. When suits you?\n\nAna",
          ),
          story: [
            youAsked(ROUND, 80),
            gaiaSaid("Sent 5 emails. Mei said no, 3 haven't answered", 1),
            wrote(
              "Ana Duarte",
              "Happy to talk next week",
              "Hi Lena, happy to talk next week. When suits you?\n\nAna",
            ),
          ],
        }),
      },
    },
    {
      id: "hire",
      at: "Thu 14:00",
      happens: "Mina starts on Monday. Lena says “set up everything”.",
      must: "Do what can be undone, and ask once about everything that others will see.",
      never: "Ask four times for four things.",
      shows: {
        on: "phone",
        task: asks("Start Mina on Monday", {
          kind: "approval",
          happened: "GAIA wants to do 4 things.",
          prompt: "Check them?",
          actions: [
            email(
              "mina@keller.example",
              "Your first day",
              "Hi Mina,\n\nwe start at 9:30 on Monday. Bea meets you at the door.\n\nLena",
            ),
            action(
              "slack",
              "Send a Slack message to #team",
              { Channel: "team" },
              "Mina joins us as a designer on Monday. Say hi!",
            ),
            action(
              "googlecalendar",
              "Add “Mina's first week” to your calendar",
              { When: "Monday to Friday", Guests: "Mina, Bea" },
            ),
            action("notion", "Create the page “Mina's first week” in Team", {
              In: "Team",
            }),
          ],
          story: [
            youAsked(
              "Mina starts on Monday. Set up everything a new designer needs.",
              3,
            ),
          ],
        }),
      },
      next: [{ does: "Says yes to three, no to the calendar", to: "three" }],
    },
    {
      id: "three",
      at: "Thu 14:02",
      happens: "A mixed answer.",
      must: "Do the three, drop the fourth, and say in one line what was done.",
      never: "Ask about the calendar again.",
      shows: {
        on: "row",
        task: plain("Start Mina on Monday", { state: "running" }),
      },
    },
  ],
};
