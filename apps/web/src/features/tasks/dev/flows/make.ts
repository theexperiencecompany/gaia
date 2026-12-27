import type {
  AskAction,
  AskCost,
  AskDraft,
  AskFact,
  AskFile,
  AskMail,
  AskOption,
  AskStep,
  TaskAskResponse,
  TaskNeed,
  TaskResponse,
} from "@shared/api/generated";

import { waysFor } from "@/features/tasks/dev/flows/ways";

const HOUR_MS = 3_600_000;

/** A moment so many hours before now, as the API sends it. */
const ago = (hours: number) =>
  new Date(Date.now() - hours * HOUR_MS).toISOString();

let made = 0;
const nextId = (kind: string) => `${kind}-${++made}`;

const GROUPS: Record<TaskNeed, TaskAskResponse["group"]> = {
  question: "decide",
  approval: "decide",
  draft: "reply",
  read: "look",
  blind: "fix",
  broken_link: "fix",
  connect: "fix",
  reconnect: "fix",
  undelivered: "fix",
};

type Asked = Partial<Omit<TaskAskResponse, "kind" | "id" | "ways">> &
  Pick<TaskAskResponse, "kind" | "prompt">;

/** A task that asks something of the user, as the API returns it. */
export function asks(
  title: string,
  ask: Asked,
  task: Partial<TaskResponse> = {},
): TaskResponse {
  const isDone = ask.kind === "read";
  const made = {
    actions: [],
    after: null,
    answer_by: null,
    app: null,
    asked_at: null,
    asked_back: null,
    because: null,
    choices: [],
    commits: false,
    connects: null,
    connects_name: null,
    draft: null,
    elsewhere: null,
    facts: [],
    files: [],
    found: null,
    group: GROUPS[ask.kind],
    happened: null,
    id: nextId("ask"),
    is_missed: false,
    mail: null,
    mails: [],
    options: [],
    problem: null,
    result: null,
    story: [],
    takes_minutes: null,
    talk: [],
    ...ask,
  };
  return {
    ...plain(title, { ...task, state: isDone ? "done" : "waiting" }),
    completed_at: isDone ? ago(0.2) : null,
    needs: ask.kind,
    ask: { ...made, ways: waysFor(made) },
  };
}

/** A task that asks nothing. */
export const plain = (
  title: string,
  task: Partial<TaskResponse> = {},
): TaskResponse => ({
  id: nextId("task"),
  title,
  assignee: "gaia",
  state: "on_demand",
  apps: [],
  ask: null,
  asks_again_at: null,
  completed_at: null,
  created_at: ago(20),
  delivery: "now",
  delivery_channel: null,
  due_at: null,
  due_on: null,
  due_time: null,
  failure: null,
  flags: [],
  going_out: null,
  carrying_out: null,
  closes_at: null,
  is_tidied: false,
  icon: null,
  icon_color: null,
  is_reminder: false,
  is_repeating: false,
  latest_run: null,
  needs: null,
  parent_id: null,
  parent_title: null,
  pause_reason: null,
  priority: "none",
  progress: { done: 0, total: 0 },
  run_count: 0,
  triggers: [],
  waiting_for: null,
  ...task,
});

/** What the user told GAIA to do, as the first step of an ask's story. */
export const youAsked = (text: string, hours = 20): AskStep => ({
  address: null,
  by: "you",
  did: "asked GAIA",
  text,
  at: ago(hours),
  app: null,
  is_talk: false,
  name: null,
  said: null,
});

/** What GAIA told them on the way. */
export const gaiaSaid = (text: string, hours = 2): AskStep => ({
  address: null,
  by: "gaia",
  did: "worked on this",
  text,
  at: ago(hours),
  app: null,
  is_talk: false,
  name: null,
  said: null,
});

/** Somebody's message that began it. */
export const wrote = (
  name: string,
  said: string,
  text: string,
  app = "gmail",
  hours = 1,
  address: string | null = null,
): AskStep => ({
  address,
  by: "them",
  did: app === "gmail" ? "emailed you" : "wrote to you",
  name,
  said,
  text,
  app,
  at: ago(hours),
  is_talk: false,
});

export const mail = (
  from_name: string,
  said: string,
  body: string,
  app = "gmail",
  from_address: string | null = null,
): AskMail => ({ app, at: ago(1), body, from_address, from_name, said });

export const draft = (
  to_name: string,
  address: string,
  subject: string,
  body: string,
  more: Partial<AskDraft> = {},
): AskDraft => ({
  to_name,
  call_name: to_name.split(" ")[0],
  to: [address],
  cc: [],
  subject,
  body,
  replies: [],
  is_reworded: false,
  ...more,
});

export const fact = (text: string, said_by: string, said: string): AskFact => ({
  text,
  said,
  said_by,
  said_at: ago(30),
  is_own: false,
});

export const option = (
  name: string,
  facts: Readonly<Record<string, string>>,
): AskOption => ({
  name,
  facts: Object.entries(facts).map(([label, value]) => ({ label, value })),
});

/** A file on an ask, as it was when it was asked about. */
export const file = (
  name: string,
  type: string,
  more: Partial<AskFile> = {},
): AskFile => ({
  id: nextId("file"),
  name,
  type,
  size_bytes: 48_213,
  pages: null,
  glance: null,
  render: "download",
  artifact: null,
  can_open: true,
  can_leave_out: true,
  ...more,
});

/** An email GAIA would send. */
export const email = (
  to: string,
  about: string,
  body: string,
  files: AskFile[] = [],
): AskAction => ({
  id: nextId("action"),
  app: "gmail",
  headline: `Email ${to} about “${about}”`,
  name: /^Hi (\w+),/.exec(body)?.[1] ?? null,
  to,
  about,
  files,
  cost: null,
  details: [
    {
      label: "Message",
      value: body.split(/\s+/).join(" "),
      expandable: true,
      written: body,
    },
  ],
});

/** Anything else it would do, with the facts to check. */
export const action = (
  app: string,
  headline: string,
  facts: Readonly<Record<string, string>> = {},
  written?: string,
): AskAction => ({
  id: nextId("action"),
  app,
  headline,
  name: null,
  to: null,
  about: null,
  files: [],
  cost: null,
  details: [
    ...Object.entries(facts).map(([label, value]) => ({ label, value })),
    ...(written
      ? [
          {
            label: "Message",
            value: written.split(/\s+/).join(" "),
            expandable: true,
            written,
          },
        ]
      : []),
  ],
});

/** Something it would pay for, with the price read on the page. */
export const payment = (
  headline: string,
  cost: Partial<AskCost> & Pick<AskCost, "total">,
): AskAction => ({
  ...action("browser", headline),
  cost: { parts: [], paid_with: null, limit: null, over: null, ...cost },
});
