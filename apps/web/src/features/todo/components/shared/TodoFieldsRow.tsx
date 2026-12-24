"use client";

import type { TodoModel } from "@shared/api/generated";
import DateFieldChip from "@/features/todo/components/fields/DateFieldChip";
import LabelsFieldChip from "@/features/todo/components/fields/LabelsFieldChip";
import PriorityFieldChip from "@/features/todo/components/fields/PriorityFieldChip";
import ProjectFieldChip from "@/features/todo/components/fields/ProjectFieldChip";
import {
  Priority,
  type Priority as PriorityType,
  type Project,
} from "@/types/features/todoTypes";

const PRIORITY_CHIP_CLASS: Record<PriorityType, string> = {
  [Priority.HIGH]: "text-red-400 bg-red-400/20",
  [Priority.MEDIUM]: "text-yellow-400 bg-yellow-400/20",
  [Priority.LOW]: "text-blue-400 bg-blue-400/20",
  [Priority.NONE]: "text-zinc-500",
};

interface TodoFieldsRowProps {
  todo: Pick<TodoModel, "priority" | "project_id" | "due_date" | "labels">;
  projects: Project[];
  onPriorityChange: (priority: PriorityType) => void;
  onProjectChange: (projectId: string) => void;
  onDateChange: (date?: string, timezone?: string) => void;
  onLabelsChange: (labels: string[]) => void;
  className?: string;
  userTimezone?: string; // User's preferred timezone
}

export default function TodoFieldsRow({
  todo,
  projects,
  onPriorityChange,
  onProjectChange,
  onDateChange,
  onLabelsChange,
  className,
  userTimezone,
}: Readonly<TodoFieldsRowProps>) {
  const priority = todo.priority ?? Priority.NONE;
  return (
    <div className={`flex flex-wrap gap-2 ${className || ""}`}>
      <ProjectFieldChip
        value={todo.project_id ?? undefined}
        projects={projects}
        onChange={onProjectChange}
      />
      <PriorityFieldChip
        value={priority}
        onChange={onPriorityChange}
        className={PRIORITY_CHIP_CLASS[priority]}
      />
      <DateFieldChip
        value={todo.due_date ?? undefined}
        onChange={onDateChange}
        timezone={userTimezone}
      />
      <LabelsFieldChip value={todo.labels ?? []} onChange={onLabelsChange} />
    </div>
  );
}
