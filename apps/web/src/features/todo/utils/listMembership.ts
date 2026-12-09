import type { TodoUpdate } from "@/types/features/todoTypes";

/** The fields the todo views filter on: completion, due day, project, priority and labels. */
const LIST_MEMBERSHIP_FIELDS = [
  "completed",
  "due_date",
  "project_id",
  "priority",
  "labels",
] as const satisfies readonly (keyof TodoUpdate)[];

/** Whether an update can move the todo onto or off the list a view is showing. */
export function changesListMembership(updates: TodoUpdate): boolean {
  return LIST_MEMBERSHIP_FIELDS.some((field) => updates[field] !== undefined);
}
