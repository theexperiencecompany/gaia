"use client";

import { PlusSignIcon } from "@icons";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import TaskSection from "@/features/tasks/components/TaskSection";
import { useAppName } from "@/features/tasks/hooks/useAppName";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { sorted, type TaskView } from "@/features/tasks/model/viewModel";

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
  const open = sorted(
    tasks.filter((task) => task.state !== "done"),
    view.sort,
  );
  const done = tasks.filter((task) => task.state === "done");
  const doneToday = done.filter((task) => task.isDoneToday);
  const earlier =
    view.showDone || isSearching
      ? done.filter((task) => !task.isDoneToday)
      : [];
  const repeating = open.filter((task) => isRepeating(task.when));
  const running = repeating.filter((task) => task.state !== "paused");
  const turnedOff = repeating.filter((task) => task.state === "paused");
  // With nothing running, the ones switched off are the whole list, so they show.
  const shownRepeating =
    view.showOff || isSearching || running.length === 0
      ? [...running, ...turnedOff]
      : running;
  const oneOff = open.filter((task) => !isRepeating(task.when));
  // By date, a new task is typed where undated ones begin and lands there; otherwise on top.
  const isDated = (task: Task) =>
    view.sort === "due" && task.when.order !== undefined;
  const dated = oneOff.filter(isDated);
  const undated = oneOff.filter((task) => !isDated(task));
  const isEmpty =
    open.length + doneToday.length + earlier.length === 0 && !draftRow;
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
          hoverTone="bright"
          aria-label={`New task: ${title}`}
          onPress={onNew}
          className="size-7 min-w-7"
        >
          <PlusSignIcon className="size-4" />
        </GaiaButton>
      }
    >
      {isEmpty && (
        <p className="px-2 py-2 text-sm leading-5 text-zinc-500">
          {view.app === "all"
            ? emptyLine
            : `Nothing here uses ${appName(view.app)}.`}
        </p>
      )}
      <TaskRows tasks={dated} onToggleDone={onToggleDone} onOpen={onOpen} />
      {draftRow}
      <TaskRows
        tasks={[...undated, ...doneToday, ...earlier]}
        onToggleDone={onToggleDone}
        onOpen={onOpen}
      />
      {shownRepeating.length > 0 && (
        <>
          <h3 className="px-2 pt-6 pb-1 text-[13px] font-medium text-zinc-400">
            {repeatingTitle}
          </h3>
          <TaskRows
            tasks={shownRepeating}
            onToggleDone={onToggleDone}
            onOpen={onOpen}
          />
        </>
      )}
    </TaskSection>
  );
}
