import { Section } from "@/features/tasks/components/Section";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** What GAIA closed lately because nobody touched it: one quiet line that opens to them, each to be reopened. */
export function LetGoTasks({
  tasks,
  onOpen,
  onToggleDone,
}: {
  tasks: Task[];
  onOpen: (task: Task) => void;
  onToggleDone: (task: Task) => void;
}) {
  if (tasks.length === 0) return null;
  const closed =
    tasks.length === 1
      ? "GAIA closed a task nobody touched"
      : `GAIA closed ${tasks.length} tasks nobody touched`;
  return (
    <Section title={closed}>
      <TaskRows tasks={tasks} onOpen={onOpen} onToggleDone={onToggleDone} />
    </Section>
  );
}
