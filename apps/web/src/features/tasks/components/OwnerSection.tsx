"use client";

import { PlusSignIcon } from "@icons";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import TaskSection from "@/features/tasks/components/TaskSection";
import { useAppName } from "@/features/tasks/hooks/useAppName";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { listed, type TaskView } from "@/features/tasks/model/viewModel";

/**
 * One owner's tasks. Open ones first, today's finished ones crossed out below,
 * older finished ones when the view asks for them. Repeating tasks, which never
 * finish, sit under their own label.
 */
export default function OwnerSection({
  id,
  title,
  repeatingTitle,
  tasks,
  view,
  onToggleDone,
  onOpen,
  onNew,
  draftRow,
  emptyLine,
}: {
  id: string;
  title: string;
  repeatingTitle: string;
  /** What the section says when nothing is in it. */
  emptyLine: string;
  tasks: Task[];
  view: TaskView;
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  onNew: () => void;
  /** A to-do being typed, shown above this section's rows. */
  draftRow?: ReactNode;
}) {
  const appName = useAppName();
  const isSearching = view.query.trim() !== "";
  const open = tasks.filter((task) => task.state !== "done");
  const { dated, undated, repeating } = listed(tasks, view);
  // A repeat you switched off still counts, though the view may hide its row.
  const isEmpty = open.length + undated.length === 0 && !draftRow;
  // A search leaves out a section it finds nothing in; the page says so if that is all of them.
  if (isEmpty && isSearching) return null;

  return (
    <TaskSection
      id={id}
      title={title}
      count={open.length > 0 ? open.length : undefined}
      action={
        <GaiaButton
          isIconOnly
          size="sm"
          variant="quiet"
          tone="faint"
          hoverTone="ink"
          aria-label={`New task: ${title}`}
          onPress={onNew}
          className="size-7 min-w-7"
        >
          <PlusSignIcon className="size-4" />
        </GaiaButton>
      }
    >
      {isEmpty && (
        <p className="px-2 py-2 text-sm leading-5 text-ink-muted">
          {view.app === "all"
            ? emptyLine
            : `Nothing here uses ${appName(view.app)}.`}
        </p>
      )}
      <TaskRows tasks={dated} onToggleDone={onToggleDone} onOpen={onOpen} />
      {draftRow}
      <TaskRows tasks={undated} onToggleDone={onToggleDone} onOpen={onOpen} />
      {repeating.length > 0 && (
        <>
          {/* Nothing above it to tell them apart from: each says itself when it comes round. */}
          {dated.length + undated.length > 0 && (
            <h3 className="px-2 pt-5 pb-1 text-sm font-medium text-ink-muted">
              {repeatingTitle}
            </h3>
          )}
          <TaskRows
            tasks={repeating}
            onToggleDone={onToggleDone}
            onOpen={onOpen}
          />
        </>
      )}
    </TaskSection>
  );
}
