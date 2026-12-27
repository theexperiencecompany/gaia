/** A task as the page draws it, worked out from what the API sends (toTask). */

import type {
  TaskState as ApiTaskState,
  BlindReason,
  ChecklistItem,
  EventTriggerInput,
  LastAnswer,
  NotificationChannel,
  Priority,
  TaskAskResponse,
  TaskCarryingOut,
  TaskDelivery,
  TaskFailure,
  TaskFlag,
  TaskGoingOut,
  TaskLink,
  TaskNeed,
  TaskNote,
  TaskProgress,
  WatchCondition,
  WatchSource,
  WatchTemplate,
  WebhookSigning,
} from "@shared/api/generated";

export type {
  ChecklistItem,
  Priority,
  WatchCondition,
  WatchSource,
  WebhookSigning,
};

export type Assignee = "you" | "gaia";

export type Delivery = TaskDelivery;

/** follow: when another task finishes. */
export type WhenKind =
  | "anytime"
  | "at"
  | "schedule"
  | "event"
  | "watch"
  | "follow";

/** An event's own settings, by its trigger's keys. */
export type TriggerData = NonNullable<EventTriggerInput["config"]>;

/** What an edit of an event sends back as it came: the parts the page has no control for. */
export type EventExtras = Pick<
  EventTriggerInput,
  | "account_id"
  | "conditions"
  | "match"
  | "action"
  | "cooldown_seconds"
  | "repeat_cooldown"
>;

/** When a repeating task stops on its own: after a number of runs, or a last day (yyyy-MM-dd). */
export interface TaskEnds {
  afterRuns?: number;
  onDate?: string;
}

export interface WatchView {
  /** The user's words, read once by the model. */
  sentence: string;
  kind: WatchTemplate;
  source: WatchSource;
  condition: WatchCondition;
  /** The latest reading, and when it was taken (ISO). */
  reading?: { value: string; at: string };
  everyMinutes: number;
  /** Every watch ends by this (ISO); unset until it is saved. */
  expiresAt?: string;
  /** Unset while GAIA can see it. */
  blind?: { reason: BlindReason; why?: string };
  /** Times it has told you, read against ends.afterRuns. */
  alerts: number;
}

export interface WebhookView {
  /** Where another service sends to; unset until the task is saved. */
  url?: string;
  signing: WebhookSigning;
  /** Only while it is being set up: the API never sends one back. */
  secret?: string;
  /** ISO, after the first delivery. */
  lastReceived?: string;
}

export interface TaskWhen {
  kind: WhenKind;
  /** The saved trigger behind it; unset for a date on your own to-do and for a new one. */
  triggerId?: string;
  /** How it reads in one short line; built from the fields below by whenModel. */
  label?: string;
  /** The full schedule in words, where the short label had to fall back to a generic one. */
  detail?: string;
  overdue?: boolean;
  isToday?: boolean;
  /** Days from today until it is due or next runs; drives soonest-first order. */
  order?: number;
  /** At: yyyy-MM-dd, and an optional HH:mm. */
  date?: string;
  time?: string;
  cron?: string;
  timezone?: string;
  /** Schedule: 2 for every other week, and the Monday of a week that counts. Unset is every week. */
  everyWeeks?: number;
  weeksFrom?: string;
  /** Event: the trigger's slug, and the app it belongs to. */
  trigger?: string;
  app?: string;
  triggerData?: TriggerData;
  /** Event: "only when ...", in words. */
  condition?: string;
  extras?: EventExtras;
  webhook?: WebhookView;
  watch?: WatchView;
  /** Watch: the words GAIA has still to read. */
  sentence?: string;
  /** Follow: the task it waits for. */
  afterTaskId?: string;
  ends?: TaskEnds;
}

/** What a task needs from you, in the list's words. */
export type Need = TaskNeed;

export type ShownState = Exclude<ApiTaskState, "on_demand">;

/** One thing GAIA did in a run. */
export interface RunCall {
  id: string;
  app?: string;
  text: string;
  hasFailed: boolean;
}

export interface TaskRun {
  id: string;
  startedAt: string;
  outcome: "success" | "failed" | "stopped" | "skipped" | "running";
  summary: string;
  trace: RunCall[];
  conversationId?: string;
}

/** The mail thread a task belongs to. */
export interface TaskSource {
  app: string;
  url: string;
}

/** An app a task uses. */
export interface TaskAppRef {
  id: string;
  name: string;
  isConnected: boolean;
}

/** Why GAIA switched a task off. */
export type PauseReason =
  | "user_dormant"
  | "integration_expired"
  | "integration_never_connected"
  | "subscription_lapsed"
  | "invalid_schedule"
  | "owner_not_found"
  | "member_removed"
  | "trigger_retired";

export interface Task {
  id: string;
  createdAt: string;
  title: string;
  /** Your notes on a to-do, or what GAIA should do; unset until the task is opened, empty when it has none. */
  body?: string;
  assignee: Assignee;
  state: ShownState;
  /** Nothing starts it but you pressing Run now. */
  isOnDemand?: boolean;
  /** What you chose starts it; others are the ones after the first. */
  when: TaskWhen;
  others: TaskWhen[];
  need?: Need;
  ask?: TaskAskResponse;
  /** A reply GAIA sends by itself in a moment, unless you stop it. */
  goingOut?: TaskGoingOut;
  /** When it asks again what you left for later (ISO). */
  asksAgainAt?: string;
  /** How far GAIA is with several things you said yes to together. */
  carryingOut?: TaskCarryingOut;
  /** When GAIA closes it because nobody touches it, unless you do (ISO). */
  closesAt?: string;
  /** GAIA closed it within the last week because nobody touched it any more. */
  isTidied: boolean;
  /** What GAIA is waiting for on its own, in words; kept apart from the When you set. */
  waitingFor?: string;
  /** When GAIA looks again by itself (ISO). */
  nextCheck?: string;
  /** When GAIA works on it next, of the starts it has now. */
  nextRun?: string;
  apps: TaskAppRef[];
  /** Unset when you switched it off yourself. */
  pauseReason?: PauseReason;
  source?: TaskSource;
  priority: Priority;
  flags: TaskFlag[];
  /** GAIA's own files about the task. */
  notes: TaskNote[];
  /** One thing GAIA offers to do for you on your own to-do. */
  offer?: string;
  parentId?: string;
  parentTitle?: string;
  isByGaia: boolean;
  /** It was asked for in a chat, rather than set up on the page. */
  isFromChat: boolean;
  /** A colour alone tints the mark its state gives it. */
  icon?: { name?: string; color: string };
  checklist: ChecklistItem[];
  progress: TaskProgress;
  /** The newest run did not work: why, and what GAIA does about it. */
  failure?: TaskFailure;
  runCount: number;
  delivery: Delivery;
  /** The one place a "now" result goes to; unset is the user's usual one. */
  channel?: NotificationChannel;
  /** GAIA may look in the apps but never change anything there. */
  isReadOnly: boolean;
  related: TaskLink[];
  children: Task[];
  /** A to-do that is only a message at a time: GAIA does no work for it. */
  isReminder: boolean;
  /** Finished today: stays visible, crossed out, until tomorrow. */
  isDoneToday: boolean;
  /** The Inbox desk, which also shows the rest of your mail. */
  isInbox: boolean;
  /** The chat its runs happen in; unset before the first one. */
  chatId?: string;
  /** What you last answered it, whatever that was for. */
  lastAnswer?: LastAnswer;
}

/** What the list was asked for beyond the open tasks. */
export interface TaskListQuery {
  search: string;
  includeDone: boolean;
}
