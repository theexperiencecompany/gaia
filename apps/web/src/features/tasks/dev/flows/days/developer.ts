import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  action,
  asks,
  gaiaSaid,
  plain,
  youAsked,
} from "@/features/tasks/dev/flows/make";

const MERGE =
  "When Leo's fix is ready, check it against last month's payments and merge it if it holds.";

/** Work that starts by itself, a risky yes, and an answer that comes from somewhere else. */
export const DEVELOPER: Day = {
  id: "developer",
  person: "Tom, developer in a small team",
  who: "Wants GAIA to be quiet unless something is wrong.",
  setUp: [
    "GitHub, Linear and Slack connected",
    `Told GAIA: “${MERGE}”`,
    "“Every Friday at 4, write the release notes from what we merged”",
    "“If the build breaks on main, tell me right away”",
  ],
  moments: [
    {
      id: "ready",
      at: "Wed 10:15",
      happens: "Leo's pull request is ready and GAIA checked it.",
      must: "Say what it checked and what it found, then ask: a merge can't be taken back quietly.",
      never:
        "Merge because he said “merge it if it holds” weeks ago and the change has grown since.",
      shows: {
        on: "phone",
        task: asks("Stop charging people twice", {
          kind: "approval",
          prompt: "Merge “Skip events Stripe sends twice” into main?",
          app: "github",
          actions: [
            action(
              "github",
              "Merge “Skip events Stripe sends twice” into main",
              {
                Repository: "studio-api",
                Change: "1 file, 1 line",
                Checks: "All 14 passed",
              },
            ),
          ],
          story: [
            youAsked(MERGE, 60),
            gaiaSaid(
              "Leo's fix works: the 3 people charged twice last month would have paid once",
              0.5,
            ),
          ],
        }),
      },
      next: [
        { does: "Yes", to: "merged" },
        { does: "“No, have Leo add a test first”", to: "test" },
        { does: "Merges it himself on GitHub", to: "himself" },
      ],
    },
    {
      id: "merged",
      at: "Wed 10:16",
      happens: "He says yes.",
      must: "Merge that exact version. If new commits arrived since he read it, ask again.",
      never: "Merge code he never saw.",
    },
    {
      id: "test",
      at: "Wed 10:16",
      happens: "A no, with what to do instead.",
      must: "Don't merge. Ask Leo for a test, showing Tom the comment first, and wait for it.",
      never: "Merge and then ask for the test.",
      shows: {
        on: "phone",
        task: asks("Stop charging people twice", {
          kind: "approval",
          prompt: "Comment on Leo's pull request?",
          app: "github",
          actions: [
            action(
              "github",
              "Comment on “Skip events Stripe sends twice”",
              {},
              "Looks right to me. Could you add a test that sends the same event twice before we merge?",
            ),
          ],
          story: [
            youAsked(MERGE, 60),
            {
              ...youAsked("No, have Leo add a test first", 0.1),
              did: "said no to 1 thing",
            },
          ],
        }),
      },
    },
    {
      id: "himself",
      at: "Wed 10:20",
      happens: "It was merged on GitHub before he answered.",
      must: "Notice, take the question away everywhere, and finish the task.",
      never: "Leave a card whose yes does nothing.",
    },
    {
      id: "red",
      at: "Wed 23:50",
      happens: "The build breaks on main at night.",
      must: "Tell him right away: he asked for exactly that. Say which change broke it.",
      never: "Hold it for the morning brief, or write again for every retry.",
      shows: {
        on: "message",
        text: "The build on main broke 2 minutes ago, after “Faster exports” by Sana. 1 test fails: export_empty_file.",
        buttons: ["Tell Sana", "Got it"],
      },
      next: [{ does: "It's green again 6 minutes later", to: "green" }],
    },
    {
      id: "green",
      at: "Wed 23:58",
      happens: "Somebody fixed it.",
      must: "Say so once, in one line, only because it had alarmed him.",
    },
    {
      id: "notes",
      at: "Fri 16:00",
      happens: "Release notes, and this week nothing was merged.",
      must: "Say in the brief that there is nothing to write. No empty document.",
      never: "Invent changes, or send “I ran the task”.",
      shows: {
        on: "row",
        task: plain("Write the release notes", {
          state: "standing",
          is_repeating: true,
          run_count: 9,
          delivery: "brief",
        }),
      },
    },
  ],
};
