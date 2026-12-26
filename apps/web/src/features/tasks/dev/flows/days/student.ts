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

const WATCH = "Tell me when a backend internship opens at Northwind or Lumen.";

/** Applications, an interview that clashes with an exam, and a page that closes. */
export const STUDENT: Day = {
  id: "student",
  person: "Arjun, student looking for an internship",
  who: "Final year, 30 applications open, forgets deadlines, lives on his phone.",
  setUp: [
    "Gmail, Google Calendar and Telegram connected",
    `Told GAIA: “${WATCH}”`,
    "“Quiz me on databases every evening at 8 until the exam on the 14th”",
  ],
  moments: [
    {
      id: "opens",
      at: "Mon 11:05",
      happens: "Northwind posts a backend internship. It closes in 3 days.",
      must: "Tell him within the hour, with the deadline, and offer the next step.",
      never: "Tell him again when the page changes a word.",
      shows: {
        on: "message",
        text: "Northwind opened a backend internship. It closes on Thursday at midnight.\n\nShould I fit your CV to it?",
        buttons: ["Yes", "Just remind me", "Not this one"],
      },
      next: [
        { does: "Yes", to: "cv" },
        { does: "Just remind me", to: "remind" },
      ],
    },
    {
      id: "remind",
      at: "Mon 11:06",
      happens: "He only wants a reminder.",
      must: "Remind him on Wednesday evening, early enough to still apply.",
      never: "Remind him at midnight on Thursday.",
    },
    {
      id: "cv",
      at: "Mon 11:20",
      happens: "GAIA finished a version of his CV for this job.",
      must: "Show what it changed, never invent experience, and leave sending to him.",
      never: "Add a skill he doesn't have.",
      shows: {
        on: "page",
        task: asks("Apply to Northwind", {
          kind: "read",
          happened: "Your CV for Northwind is ready.",
          prompt: "Take a look?",
          result:
            "I changed 3 things and invented nothing.\n\n| | Before | Now |\n|---|---|---|\n| First line | Student of computer science | Backend student, 2 shipped APIs |\n| Projects | 5 listed | The 2 that use Postgres, first |\n| Skills | 21 | The 9 the job asks for |\n\nThey ask for Kafka, which I don't see anywhere in your work.",
          story: [youAsked("Yes, fit my CV to it", 0.4)],
        }),
      },
      next: [
        { does: "Asks: “I used Kafka at the hackathon, add it”", to: "kafka" },
      ],
    },
    {
      id: "kafka",
      at: "Mon 11:31",
      happens: "He gives a fact GAIA didn't know.",
      must: "Add it, and remember it for the next application.",
    },
    {
      id: "interview",
      at: "Wed 15:40",
      happens:
        "Northwind invites him: Friday 10:00 or Monday 14:00. His exam is on Friday at 9:30.",
      must: "See the clash, say it, and suggest Monday.",
      never: "Offer Friday as if it were free.",
      shows: {
        on: "phone",
        task: asks("Interview at Northwind", {
          kind: "question",
          happened: "Northwind wants to interview you.",
          prompt: "Which time?",
          choices: ["Monday 14:00", "Friday 10:00"],
          options: [
            option("Monday 14:00", {
              "That day": "Nothing else",
              "To get ready": "4 days",
            }),
            option("Friday 10:00", {
              "That day": "Exam at 9:30",
              "To get ready": "1 day",
            }),
          ],
          because:
            "Your database exam is on Friday at 9:30, so Monday is the one that works.",
          mail: mail(
            "Priya Shah",
            "Friday at 10 or Monday at 2?",
            "Hi Arjun,\n\nwe'd love to talk. Would Friday at 10:00 or Monday at 14:00 work for you?\n\nPriya",
          ),
          story: [
            wrote(
              "Priya Shah",
              "Friday at 10 or Monday at 2?",
              "Hi Arjun,\n\nwe'd love to talk. Would Friday at 10:00 or Monday at 14:00 work for you?\n\nPriya",
            ),
          ],
        }),
      },
      next: [
        { does: "Monday 14:00", to: "booked" },
        { does: "“Neither, ask for Tuesday after 3”", to: "tuesday" },
        { does: "Doesn't answer all day", to: "nudge" },
      ],
    },
    {
      id: "booked",
      at: "Wed 15:41",
      happens: "He picks Monday.",
      must: "Answer Priya, put it in his calendar with the link, and offer to prepare on Sunday.",
      never: "Book it before Priya's answer if she asked to confirm.",
    },
    {
      id: "tuesday",
      at: "Wed 15:41",
      happens: "He wants neither and names his own time.",
      must: "Ask Priya for Tuesday after 3, showing him the text first.",
      never: "Pick Monday because it was suggested.",
    },
    {
      id: "nudge",
      at: "Wed 20:30",
      happens: "The recruiter waits and he hasn't answered.",
      must: "Ask once more, shorter, because somebody is waiting.",
      never: "Answer for him.",
      shows: {
        on: "message",
        text: "Priya at Northwind is still waiting. Monday at 14:00?",
        buttons: ["Yes", "Another time"],
      },
    },
    {
      id: "quiz",
      at: "Every day 20:00",
      happens: "The evening quiz, on day 6 of 10.",
      must: "Ask new questions, more of what he got wrong, and stop by itself after the 14th.",
      never: "Repeat yesterday's questions, or go on after the exam.",
      shows: {
        on: "row",
        task: plain("Quiz me on databases", {
          state: "standing",
          is_repeating: true,
          run_count: 6,
        }),
      },
    },
    {
      id: "closed",
      at: "Thu 9:00",
      happens: "Lumen's job page now asks for a sign-in, so GAIA can't see it.",
      must: "Say so after a day of trying, and offer another place to look.",
      never: "Stay silent and let him think it still watches.",
      shows: {
        on: "phone",
        task: asks("Internships at Lumen", {
          kind: "blind",
          happened: "GAIA can't see Lumen's jobs right now.",
          prompt: "Look somewhere else?",
          because: "The page asks for a sign-in. GAIA keeps trying.",
          story: [
            youAsked(WATCH, 200),
            gaiaSaid("Told you about Northwind", 70),
          ],
        }),
      },
      next: [{ does: "“They post on LinkedIn too”", to: "elsewhere" }],
    },
    {
      id: "elsewhere",
      at: "Thu 9:02",
      happens: "He names another page.",
      must: "Watch that one from now on and say what it shows today.",
    },
  ],
};
