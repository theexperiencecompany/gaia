import type { TaskDelivery } from "../api/generated";

/** The deliveries a task can move to when briefs turn off. */
export const BRIEF_FREE_DELIVERIES = [
  "now",
  "silent",
] as const satisfies readonly TaskDelivery[];

export type BriefFreeDelivery = (typeof BRIEF_FREE_DELIVERIES)[number];

export const WORKFLOW_DELIVERY_COPY: Record<
  TaskDelivery,
  { label: string; description: string }
> = {
  now: {
    label: "Tell me now",
    description: "GAIA messages you with the result as soon as each run ends.",
  },
  brief: {
    label: "Add to my brief",
    description: "Results wait for your next daily brief.",
  },
  silent: {
    label: "Don't notify me",
    description: "Results stay in the task. You only hear about failures.",
  },
};
