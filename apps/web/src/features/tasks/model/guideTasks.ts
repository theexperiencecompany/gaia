import type { AskDraft } from "@shared/api/generated";

import type { AskWords } from "@/features/tasks/model/askModel.types";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { NO_WHEN, onSchedule } from "@/features/tasks/model/whenModel";

const task = (id: string, title: string, more: Partial<Task>): Task => ({
  id,
  title,
  createdAt: new Date().toISOString(),
  assignee: "gaia",
  state: "standing",
  when: NO_WHEN,
  others: [],
  apps: [],
  priority: "none",
  flags: [],
  notes: [],
  isByGaia: false,
  isFromChat: false,
  checklist: [],
  progress: { done: 0, total: 0 },
  runCount: 0,
  delivery: "now",
  isReadOnly: false,
  related: [],
  children: [],
  isReminder: false,
  isDoneToday: false,
  isInbox: false,
  ...more,
});

/** What the guide types, and the task it becomes. */
export const SAID = "Every Monday at 9am, tell me who signed up and who left";
export const NUMBERS = task("guide-numbers", "Who signed up and who left", {
  when: onSchedule("0 9 * * 1"),
});
export const CHASE = task("guide-chase", "Get invoice 214 paid", {
  state: "running",
});
export const TRIP = task("guide-trip", "Find a hotel near the conference", {
  state: "running",
});
export const MOM = task("guide-mom", "Call mom", {
  assignee: "you",
  state: "open",
});
export const PHOTOS = task("guide-photos", "Pick the photos for the website", {
  assignee: "you",
  state: "open",
});

/** What GAIA does meanwhile, one thing after the other. */
export const WORK = [
  "Comparing 24 hotels",
  "Reading what guests say about noise",
  "Checking the walk to the conference",
] as const;

/** The one thing in the guide that needs you. */
export const ASKED: AskWords = {
  about: "Get invoice 214 paid",
  question: "Bright Films hasn't paid. Remind them?",
};
export const REMINDER: AskDraft = {
  to_name: "Tom Reyes",
  call_name: "Tom",
  to: ["tom@brightfilms.example"],
  cc: [],
  subject: "Invoice 214",
  body: "Hi Tom, invoice 214 was due on Monday. When does it go out?",
  replies: [],
  is_reworded: false,
};
