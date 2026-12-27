import type {
  AskButton,
  AskField,
  AskTime,
  AskWays,
  TaskAskResponse,
} from "@shared/api/generated";
import { addDays, nextMonday, set } from "date-fns";

const button = (label: string, more: Partial<AskButton> = {}): AskButton => ({
  label,
  short: null,
  is_main: true,
  answer: null,
  words: null,
  opens: null,
  needs: null,
  label_until: null,
  label_chosen: null,
  said: null,
  is_undoable: false,
  ...more,
});

const no = (label: string, more: Partial<AskButton> = {}) =>
  button(label, { is_main: false, answer: "no", ...more });

const field = (label: string, send: string): AskField => ({
  label,
  send,
  said: "GAIA is on it",
  is_undoable: false,
});

const ON_IT = { said: "GAIA is on it", is_undoable: true };
const DROP = no("Drop it", { answer: "drop" });
const STOP = no("Stop watching", { answer: "drop" });
const PICK = button("Choose one", {
  ...ON_IT,
  answer: "say",
  needs: "pick",
  label_until: "Choose one",
  label_chosen: "Answer: {chosen}",
});

const isYesNo = (choices: string[]) =>
  choices.length === 2 && choices.every((choice) => /^(yes|no)$/i.test(choice));

type Made = Omit<TaskAskResponse, "ways">;

function toApproval({ actions, mails }: Made): AskWays {
  const areMails = actions.every(
    ({ to, details }) => to && details.some(({ written }) => written),
  );
  const count = actions.length;
  const [send, dont] = areMails
    ? (["Send", "Don't send"] as const)
    : (["Yes to", "No to"] as const);
  const refusal = areMails || mails.length > 0 ? dont : `${dont} all ${count}`;
  const cost = actions[0]?.cost;
  const plain = areMails ? "Send it" : "Yes";
  const one = cost ? `Pay ${cost.total}` : plain;
  const yes =
    count === 1
      ? button(one, { answer: "yes" })
      : button(`${send} all ${count}`, {
          answer: "yes",
          needs: "ticks",
          label_chosen: `${send} {chosen}`,
          label_until: areMails ? "Tick what to send" : "Tick what to do",
        });
  const refuse =
    count === 1
      ? no(areMails ? dont : "No")
      : no(refusal, { needs: "ticks", label_chosen: `${dont} {chosen}` });
  return {
    buttons: [
      yes,
      mails.length > 0
        ? { ...refuse, label: "Leave them out", label_chosen: null }
        : refuse,
    ],
    field: field("Say what to do instead", "Do that"),
    later: [],
  };
}

function toQuestion({ choices, options, is_missed }: Made): AskWays {
  const names = options.length > 0 ? options.map(({ name }) => name) : choices;
  const words = field(
    names.length > 0
      ? "Or answer in your own words"
      : "Answer in your own words",
    "Answer",
  );
  if (is_missed) {
    const again = button("Ask me again", { answer: "again" });
    const buttons = names.length > 0 ? [PICK, again, DROP] : [again, DROP];
    return { buttons, field: words, later: [] };
  }
  const say = { ...ON_IT, answer: "say" } as const;
  const yesNo = [
    button("Yes", { ...say, words: "Yes" }),
    no("No", { ...say, words: "No" }),
  ];
  const picks = names.length > 0 ? [PICK] : [];
  return {
    buttons: isYesNo(names) ? yesNo : picks,
    field: words,
    later: [],
  };
}

function toBlind({ connects, elsewhere }: Made): AskWays {
  if (connects) return only(button("Sign in", { opens: "sign_in" }), STOP);
  const there = elsewhere
    ? [button(`Watch ${elsewhere.site}`, { answer: "yes" })]
    : [];
  return {
    buttons: [...there, STOP],
    field: field("Paste a link or name a site", "Look there"),
    later: [],
  };
}

const only = (...buttons: AskButton[]): AskWays => ({
  buttons,
  field: null,
  later: [],
});

const signIn = (label: string, connects: string | null) =>
  only(
    button(connects ? label : "Fix it", {
      opens: connects ? "sign_in" : "settings",
    }),
  );

const morning = (days: number, hour: number) =>
  set(addDays(new Date(), days), { hours: hour, minutes: 0, seconds: 0 });
const time = (
  label: string,
  at: Date,
  when: string,
  said: string,
): AskTime => ({
  label,
  at: at.toISOString(),
  when,
  said,
});
const LATER = [
  time("Tonight", morning(0, 20), "8 PM", "Back tonight at 8 PM"),
  time("Tomorrow", morning(1, 9), "9 AM", "Back tomorrow at 9 AM"),
  time("Monday", nextMonday(morning(0, 9)), "9 AM", "Back on Monday at 9 AM"),
];

/** The ways to answer an invented ask, close to those the API sends with a real one. */
export function waysFor(ask: Made): AskWays {
  const ways = answersFor(ask);
  return ask.asked_back || ask.is_missed ? ways : { ...ways, later: LATER };
}

function answersFor(ask: Made): AskWays {
  if (ask.asked_back) return only();
  switch (ask.kind) {
    case "draft":
      return {
        ...only(button(`Send to ${ask.draft?.call_name}`, { answer: "yes" })),
        later: [],
      };
    case "approval":
      return toApproval(ask);
    case "question":
      return toQuestion(ask);
    case "undelivered":
      return {
        ...only(
          ...ask.choices.map((words) =>
            button(words, { answer: "say", words }),
          ),
          no("Leave it out"),
        ),
        field: field("Give another address", "Send there"),
      };
    case "read":
      return {
        ...only(button("Mark as read", { short: "Got it", answer: "yes" })),
        field: field("Ask about this", "Ask"),
      };
    case "connect":
      return signIn("Connect", ask.connects);
    case "reconnect":
      return signIn("Sign in", ask.connects);
    case "blind":
      return toBlind(ask);
    case "broken_link":
      return only(button("Choose when it starts", { opens: "start" }));
  }
}
