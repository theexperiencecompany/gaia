import type {
  AskAction,
  AskButton,
  AskField,
  AskTime,
  AskWays,
  TaskAskResponse,
} from "@shared/api/generated";
import { addDays, nextMonday, set } from "date-fns";

type Made = Omit<TaskAskResponse, "ways">;
type Ways = Pick<AskWays, "buttons" | "field">;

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

const field = (
  label: string,
  send: string,
  more: Partial<AskField> = {},
): AskField => ({
  label,
  send,
  takes: null,
  said: "GAIA is on it",
  is_undoable: false,
  ...more,
});

const ways = (buttons: AskButton[], words: AskField | null = null): Ways => ({
  buttons,
  field: words,
});

const ON_IT = { said: "GAIA is on it", is_undoable: true } as const;
const THERE = "Watching it there now";
const DROP = button("Drop it", {
  is_main: false,
  answer: "drop",
  said: "Stopped",
  is_undoable: true,
});
const STOP = { ...DROP, label: "Stop watching" };
const PICK = button("Choose one", {
  ...ON_IT,
  answer: "say",
  needs: "pick",
  label_until: "Choose one",
  label_chosen: "Answer: {chosen}",
});
const AGAIN = button("Ask me again", { answer: "again", said: ON_IT.said });
const FIX = button("Fix it", { opens: "settings" });
const WITHOUT_IT = field("Or say what to use instead", "Send");

const areMessages = (actions: AskAction[]) =>
  actions.every(
    ({ to, details }) => to && details.some(({ written }) => written),
  );

function toAllow(actions: AskAction[]): AskButton {
  const [first] = actions;
  const count = actions.length;
  const [one, all] = areMessages(actions)
    ? (["Send it", "Send"] as const)
    : (["Yes", "Yes to"] as const);
  const yes = {
    answer: "yes",
    said: "Going ahead",
    is_undoable: true,
  } as const;
  if (count === 1)
    return button(first?.cost ? `Pay ${first.cost.total}` : one, yes);
  return button(`${all} all ${count}`, {
    ...yes,
    needs: "ticks",
    label_chosen: `${all} {chosen}`,
    label_until: areMessages(actions) ? "Tick what to send" : "Tick what to do",
  });
}

function toRefuse(actions: AskAction[]): AskButton {
  const count = actions.length;
  const areMails = areMessages(actions);
  const no = {
    is_main: false,
    answer: "no",
    said: "Left undone",
    is_undoable: true,
  } as const;
  if (count === 1) return button(areMails ? "Don't send" : "No", no);
  return button(areMails ? "Don't send" : `No to all ${count}`, {
    ...no,
    needs: "ticks",
    label_chosen: areMails ? "Don't send {chosen}" : "No to {chosen}",
  });
}

/** The no to sending mails that reached nobody somewhere else. */
function toLeaveOut({ mails }: Made): string {
  const lost = mails.filter(({ fate }) => fate !== "went_out");
  if (lost.length > 1) return "Leave them out";
  return lost[0]?.name ? `Leave ${lost[0].name} out` : "Leave it out";
}

function toApproval(ask: Made): Ways {
  const { actions, mails } = ask;
  const yes = toAllow(actions);
  const no = toRefuse(actions);
  const words = field("Ask or change something", "Send");
  if (mails.length === 0) return ways([yes, no], words);
  const to = actions.length === 1 ? actions[0].to : null;
  return ways(
    [
      to ? { ...yes, label: `Send to ${to}`, short: "Send again" } : yes,
      { ...no, label: toLeaveOut(ask), label_chosen: null },
    ],
    words,
  );
}

function toQuestion({
  choices,
  options,
  is_missed,
  takes_minutes,
}: Made): Ways {
  const names = options.length > 0 ? options.map(({ name }) => name) : choices;
  const hasNames = names.length > 0;
  const words = field(
    hasNames ? "Or answer in your own words" : "Answer in your own words",
    "Answer",
    { is_undoable: true },
  );
  const canPick = hasNames || takes_minutes;
  if (is_missed)
    return ways(canPick ? [PICK, AGAIN, DROP] : [AGAIN, DROP], words);
  const isYesNo =
    names.length === 2 && names.every((name) => /^(yes|no)$/i.test(name));
  if (!isYesNo) return ways(canPick ? [PICK] : [], words);
  return ways(
    names
      .toSorted((a, b) => b.localeCompare(a))
      .map((name, at) =>
        button(name, {
          ...ON_IT,
          is_main: at === 0,
          answer: "say",
          words: name,
        }),
      ),
    words,
  );
}

function toUndelivered(ask: Made): Ways {
  const again = ask.choices
    .slice(0, 1)
    .map((words) => button(words, { answer: "say", words, said: ON_IT.said }));
  return ways(
    [...again, button(toLeaveOut(ask), { is_main: false, answer: "no" })],
    field(
      again.length > 0 ? "Or give another address" : "Give another address",
      "Send there",
      { takes: "address" },
    ),
  );
}

/** Opens the sign-in of an app, named after it. */
function toReach(
  { connects, connects_name: name }: Made,
  short: string,
  named: string,
): AskButton {
  if (!connects) return FIX;
  return name
    ? button(`${named} ${name}`, { opens: "sign_in" })
    : button(short, { opens: "sign_in" });
}

function toBlind({ connects, elsewhere }: Made): Ways {
  if (connects) return ways([button("Sign in", { opens: "sign_in" }), STOP]);
  const there = elsewhere
    ? [
        button(`Watch ${elsewhere.site}`, {
          short: "Watch it there",
          answer: "yes",
          said: THERE,
        }),
      ]
    : [];
  return ways(
    [...there, STOP],
    field("Paste a link or name a site", "Look there", { said: THERE }),
  );
}

function answersFor(ask: Made): Ways {
  switch (ask.kind) {
    case "draft": {
      const them = ask.draft?.call_name ?? "them";
      return ways([
        button(`Send to ${them}`, {
          answer: "yes",
          said: `Sending to ${them}`,
          is_undoable: true,
        }),
      ]);
    }
    case "approval":
      return toApproval(ask);
    case "question":
      return toQuestion(ask);
    case "undelivered":
      return toUndelivered(ask);
    case "read":
      return ways(
        [button("Mark as read", { short: "Got it", answer: "yes" })],
        field("Ask about this", "Ask"),
      );
    case "connect":
      return ways([toReach(ask, "Connect", "Connect")], WITHOUT_IT);
    case "reconnect":
      return ways([toReach(ask, "Sign in", "Sign in to")], WITHOUT_IT);
    case "blind":
      return toBlind(ask);
    case "broken_link":
      return ways([button("Choose when it starts", { opens: "start" })]);
  }
}

/** When an invented ask can be put off to, on this clock. */
function laterTimes(): AskTime[] {
  const now = new Date();
  const on = (day: Date, hours: number) =>
    set(day, { hours, minutes: 0, seconds: 0, milliseconds: 0 }).toISOString();
  return [
    {
      label: "Tonight",
      at: on(now, 20),
      when: "8 PM",
      said: "Back tonight at 8 PM",
    },
    {
      label: "Tomorrow",
      at: on(addDays(now, 1), 9),
      when: "9 AM",
      said: "Back tomorrow at 9 AM",
    },
    {
      label: "Monday",
      at: on(nextMonday(now), 9),
      when: "9 AM",
      said: "Back on Monday at 9 AM",
    },
  ];
}

/** The ways to answer an invented ask: what the API sends with a real one, which ways.test.ts holds this to. */
export function waysFor(ask: Made): AskWays {
  if (ask.asked_back) return { ...ways([]), later: [] };
  const by = ask.answer_by && Date.parse(ask.answer_by);
  return {
    ...answersFor(ask),
    later: ask.is_missed
      ? []
      : laterTimes().filter(({ at }) => !by || Date.parse(at) < by),
  };
}
