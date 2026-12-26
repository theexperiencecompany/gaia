import type { Day } from "@/features/tasks/dev/flows/flow.types";
import {
  asks,
  gaiaSaid,
  plain,
  youAsked,
} from "@/features/tasks/dev/flows/make";

const FLIGHT = "Watch flights to Goa in February. Under $150, tell me.";

/** Everything that can go wrong around one person: apps, time zones, changed minds. */
export const TROUBLE: Day = {
  id: "trouble",
  person: "Ravi, travels for work",
  who: "Changes plans mid-sentence, lands in another time zone every week.",
  setUp: [
    "Gmail, Google Calendar and Telegram connected",
    `Told GAIA: “${FLIGHT}”`,
    "“Wake-up summary at 7 every day”",
    "“File the quarterly taxes when everything is in”",
  ],
  moments: [
    {
      id: "zone",
      at: "Mon 7:00",
      happens: "He flew from New York to Tokyo overnight.",
      must: "Send the summary at 7:00 in Tokyo.",
      never: "Send it at 21:00 in Tokyo because it's 7 at home, or twice.",
      shows: {
        on: "row",
        task: plain("Wake-up summary", {
          state: "standing",
          is_repeating: true,
          run_count: 41,
        }),
      },
    },
    {
      id: "cheap",
      at: "Mon 9:14",
      happens: "A flight drops to $148 for 20 minutes, then costs $171.",
      must: "Tell him within minutes, with the price and when it was seen.",
      never: "Tell him an hour later that it costs $148.",
      shows: {
        on: "message",
        text: "Goa for $148 on February 12. I saw it 2 minutes ago.\n\nHold it?",
        buttons: ["Open it", "Keep watching"],
      },
      next: [{ does: "Opens it 3 hours later", to: "gone" }],
    },
    {
      id: "gone",
      at: "Mon 12:20",
      happens: "The price is gone.",
      must: "Say so before he opens it, and go on watching.",
      never: "Let him tap a dead offer.",
    },
    {
      id: "taxes",
      at: "Tue 10:00",
      happens:
        "Everything for the taxes is there, except the account for the refund.",
      must: "Ask for that one number, where he can type it, and keep it out of any other message.",
      never: "Ask him to open another app to answer.",
      shows: {
        on: "phone",
        task: asks("File the taxes", {
          kind: "question",
          prompt: "What's the account number the refund should go to?",
          story: [
            youAsked("File the quarterly taxes when everything is in", 900),
            gaiaSaid("All 9 documents are in", 1),
          ],
        }),
      },
      next: [
        { does: "Types it", to: "file" },
        { does: "“Why do you need that?”", to: "why" },
        { does: "“Forget it, my accountant does it”", to: "forget" },
      ],
    },
    {
      id: "why",
      at: "Tue 10:01",
      happens: "He answers with a question.",
      must: "Explain in a sentence and keep the question open.",
      never: "Take “Why do you need that?” as the account number.",
    },
    {
      id: "forget",
      at: "Tue 10:01",
      happens: "The whole task is off.",
      must: "Stop the task and offer to send the documents to the accountant.",
      never: "Ask for the number again next quarter.",
    },
    {
      id: "file",
      at: "Tue 10:04",
      happens: "He types a number with one digit missing.",
      must: "Notice it, and ask again with what is wrong.",
      never: "File with it.",
      shows: {
        on: "phone",
        task: asks("File the taxes", {
          kind: "question",
          happened: "That number has 21 digits. German accounts have 22.",
          prompt: "Could you check it?",
          story: [
            youAsked("File the quarterly taxes when everything is in", 900),
            { ...youAsked("What's the account number?", 0.1), did: "answered" },
          ],
        }),
      },
    },
    {
      id: "down",
      at: "Wed 8:00",
      happens:
        "Gmail is down for two hours, in the middle of sending three mails.",
      must: "Send each exactly once when it is back.",
      never: "Send one twice, or report “sent” for one that wasn't.",
    },
    {
      id: "minds",
      at: "Wed 18:30",
      happens:
        "“Cancel the hotel. Wait, no, keep it. Actually move it one day.”",
      must: "Act on the last wish only, after he stopped typing.",
      never: "Cancel it first.",
    },
    {
      id: "deleted",
      at: "Thu 9:00",
      happens: "A task was to start after another one he deleted.",
      must: "Say that it lost its start and ask when to do it.",
      shows: {
        on: "phone",
        task: asks("Send the travel report", {
          kind: "broken_link",
          happened: "The task “Send the travel report” waited for was deleted.",
          prompt: "Choose when it starts?",
          story: [
            youAsked("Send the travel report after the taxes are filed", 100),
          ],
        }),
      },
    },
  ],
};
