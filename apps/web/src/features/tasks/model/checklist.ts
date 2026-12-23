import type { ChecklistItem } from "@/features/tasks/model/taskModel.types";

/** One request that brings the saved checklist to the edited one. */
export type ChecklistChange =
  | { kind: "remove"; id: string }
  | { kind: "edit"; id: string; title?: string; completed?: boolean }
  | {
      kind: "add";
      /** The line's id on the page until the server gives it one. */
      id: string;
      title: string;
      completed: boolean;
      /** Where it stands, when that is not the end. */
      position?: number;
    };

/** A line with no words yet is still being typed, so it is not saved. */
const isWritten = (item: ChecklistItem) => item.title.trim() !== "";

/** What turns `saved` into `edited`: removals first, so a position counts only what stays. */
export function checklistChanges(
  saved: ChecklistItem[],
  edited: ChecklistItem[],
): ChecklistChange[] {
  const before = new Map(saved.map((item) => [item.id, item]));
  const after = new Set(edited.map((item) => item.id));
  const changes: ChecklistChange[] = saved
    .filter((item) => !after.has(item.id))
    .map((item) => ({ kind: "remove", id: item.id }));

  const written = edited.filter(
    (item) => before.has(item.id) || isWritten(item),
  );
  let count = saved.filter((item) => after.has(item.id)).length;
  written.forEach((item, at) => {
    const old = before.get(item.id);
    if (!old) {
      changes.push({
        kind: "add",
        id: item.id,
        title: item.title.trim(),
        completed: item.completed,
        position: at < count ? at : undefined,
      });
      count += 1;
      return;
    }
    const title = item.title.trim();
    const isRenamed = isWritten(item) && title !== old.title;
    const isTicked = item.completed !== old.completed;
    if (isRenamed || isTicked)
      changes.push({
        kind: "edit",
        id: item.id,
        ...(isRenamed && { title }),
        ...(isTicked && { completed: item.completed }),
      });
  });
  return changes;
}
