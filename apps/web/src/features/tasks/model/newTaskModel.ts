import type { TaskCreateRequest } from "@shared/api/generated";

import {
  readSentence,
  type SentenceReading,
} from "@/features/tasks/model/sentenceModel";
import { deliveryOf } from "@/features/tasks/model/taskModel";
import { dueOf, triggerOf } from "@/features/tasks/model/toRequest";

/** The task a sentence makes. Its title already says what to do, so the body holds only what you add. */
export function requestFrom(
  read: Omit<SentenceReading, "marks">,
  details = "",
): TaskCreateRequest {
  const { assignee, when } = read;
  const trigger = triggerOf(when, assignee);
  return {
    title: read.title,
    body: details.trim() || null,
    assignee: assignee === "gaia" ? "gaia" : "user",
    priority: read.priority,
    due: dueOf(when, assignee),
    triggers: trigger ? [trigger] : [],
    app_ids: read.integrations,
    delivery: deliveryOf(read),
    // Handed to GAIA with nothing to wait for: it gets going.
    starts_now: assignee === "gaia" && !trigger,
  };
}

/** A line typed into your own list. Only GAIA can wait for an event, so one named here stays in the title. */
export function readTodo(text: string): SentenceReading {
  const read = readSentence(text, { assignee: "you" });
  const isDated = read.when.kind === "at" || read.when.kind === "schedule";
  const isWhole = !read.title || (!isDated && read.when.kind !== "anytime");
  return {
    ...read,
    assignee: "you",
    integrations: [],
    ...(isWhole && { title: text.trim(), when: { kind: "anytime" } }),
  };
}
