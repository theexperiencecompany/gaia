import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  action,
  asks,
  gaiaSaid,
  plain,
  youAsked,
} from "@/features/tasks/dev/flows/make";

const POST =
  "Every Thursday, write a LinkedIn post from what I read this week.";
const TEXT =
  "I read 31 papers about sleep this month. One line stayed with me: people who write down tomorrow's tasks fall asleep 9 minutes faster.\n\nNot the tasks they finished. The ones still open.";

/** The same work every week that must not go stale, and words in somebody's own voice. */
export const CREATOR: Day = {
  id: "creator",
  person: "Noor, researcher who writes in public",
  who: "Reads a lot, posts once a week, hates sounding like a machine.",
  setUp: [
    "Google Docs, Notion and LinkedIn connected",
    `Told GAIA: “${POST}”`,
    "“Every morning, 5 new papers about sleep. Skip anything about mice”",
  ],
  moments: [
    {
      id: "papers",
      at: "Mon 8:00",
      happens: "Only 2 new papers today, and one is about mice.",
      must: "Send the one. Say it was a quiet day.",
      never: "Fill up to five with old ones.",
      shows: {
        on: "message",
        text: "One new paper today, a quiet day.\n\nNaps and memory in people over 60: 20 minutes helped, 60 didn't. 214 people.",
      },
      next: [{ does: "“More like this, less about medicine”", to: "taste" }],
    },
    {
      id: "taste",
      at: "Mon 8:01",
      happens: "She shapes the next ones.",
      must: "Change what it looks for from tomorrow, and keep the rule about mice.",
      never: "Forget it after a week.",
    },
    {
      id: "post",
      at: "Thu 9:00",
      happens: "The weekly post is written.",
      must: "Show the whole text as it will appear, with where each number comes from.",
      never: "Post it alone, or invent a number.",
      shows: {
        on: "phone",
        task: asks("Thursday's LinkedIn post", {
          kind: "approval",
          prompt: "Post this on LinkedIn?",
          app: "linkedin",
          actions: [action("linkedin", "Post on LinkedIn", {}, TEXT)],
          because:
            "9 minutes comes from Scullin 2018, in your notes from Tuesday.",
          story: [
            youAsked(POST, 600),
            gaiaSaid(
              "You liked last week's shorter one, so this is short too",
              0.2,
            ),
          ],
        }),
      },
      next: [
        { does: "Edits a line and posts", to: "posted" },
        { does: "“Too polished. Sound like me”", to: "voice" },
        { does: "“Not this week”", to: "skip" },
      ],
    },
    {
      id: "voice",
      at: "Thu 9:02",
      happens: "A complaint about tone, not a yes.",
      must: "Rewrite from how she writes herself, and show it again.",
      never: "Post after rewriting: she hasn't seen the new words.",
    },
    {
      id: "skip",
      at: "Thu 9:02",
      happens: "She skips one week.",
      must: "Skip this one and come back next Thursday.",
      never: "Switch the whole thing off.",
    },
    {
      id: "posted",
      at: "Thu 9:03",
      happens: "Posted, but LinkedIn refuses: her sign-in ran out.",
      must: "Say it did not go out, keep her text, and post it once she signs in.",
      never: "Lose the edited line, or post twice.",
      shows: {
        on: "phone",
        task: asks("Thursday's LinkedIn post", {
          kind: "reconnect",
          happened: "GAIA was signed out of LinkedIn. Your post is safe.",
          prompt: "Sign in to LinkedIn again?",
          connects: "linkedin",
          app: "linkedin",
          story: [
            youAsked(POST, 600),
            {
              ...youAsked("Post on LinkedIn", 0.1),
              did: "said yes to 1 thing",
            },
          ],
        }),
      },
    },
    {
      id: "weekly",
      at: "6 weeks later",
      happens: "She hasn't opened the last four posts.",
      must: "Ask once whether to go on, less often, or stop.",
      never: "Go on writing for nobody, or stop without a word.",
      shows: {
        on: "row",
        task: plain("Thursday's LinkedIn post", {
          state: "standing",
          is_repeating: true,
          run_count: 10,
        }),
      },
    },
  ],
};
