"use client";

import { PlusSignIcon } from "@icons";
import { createContext, type ReactNode, useContext, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import TaskRow from "./TaskRow";
import TaskSection from "./TaskSection";
import { isRepeating, type Task } from "./taskModel";

/** The id of the task open in the sidebar, so its row can show as selected. */
export const SelectedTask = createContext<string | undefined>(undefined);

/** Soonest first: overdue, today, upcoming, then tasks with no date. */
function byDate(a: Task, b: Task): number {
  return (
    (a.when.order ?? Number.POSITIVE_INFINITY) -
    (b.when.order ?? Number.POSITIVE_INFINITY)
  );
}

/** A task's subtasks: tasks filed under it, then its checklist items as the same kind of row. */
function subtasksOf(task: Task, all: Task[]): Task[] {
  const filed = all.filter((other) => other.parentId === task.id);
  const ticks: Task[] = task.checklist.map((item) => ({
    id: item.id,
    parentId: task.id,
    title: item.title,
    assignee: task.assignee,
    state: item.completed ? "done" : "open",
    when: { kind: "anytime" },
    priority: "none",
    integrations: [],
    checklist: [],
    runs: [],
    delivery: "silent",
  }));
  return [...filed, ...ticks];
}

export function Rows({
  tasks,
  all,
  onToggleDone,
  onOpen,
  isNeedFirst = false,
}: {
  tasks: Task[];
  all: Task[];
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  isNeedFirst?: boolean;
}) {
  const selectedId = useContext(SelectedTask);
  return (
    <ul>
      {tasks.map((task) => {
        const subtasks = task.parentId ? [] : subtasksOf(task, all);
        const parent = all.find((other) => other.id === task.parentId);
        return (
          <TaskRow
            key={task.id}
            task={task}
            onToggleDone={onToggleDone}
            onOpen={onOpen}
            isSelected={task.id === selectedId}
            parentTitle={parent?.title}
            isNeedFirst={isNeedFirst}
            subtasks={
              subtasks.length > 0
                ? {
                    done: subtasks.filter((item) => item.state === "done")
                      .length,
                    total: subtasks.length,
                  }
                : undefined
            }
          />
        );
      })}
    </ul>
  );
}

/**
 * One owner's tasks. Open ones first, today's finished ones crossed out below,
 * older finished ones behind the count in the heading. GAIA's repeating tasks,
 * which never finish, sit under their own label.
 */
export function OwnerSection({
  id,
  title,
  tasks,
  all,
  splitRepeating = false,
  onToggleDone,
  onOpen,
  onNew,
  draftRow,
  emptyLine,
}: {
  id: string;
  title: string;
  /** What the section says when nothing is in it. */
  emptyLine: string;
  tasks: Task[];
  all: Task[];
  splitRepeating?: boolean;
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  onNew: () => void;
  /** A to-do being typed, shown above this section's rows. */
  draftRow?: ReactNode;
}) {
  const [showEarlier, setShowEarlier] = useState(false);
  const [showOff, setShowOff] = useState(false);
  const open = tasks.filter((task) => task.state !== "done").sort(byDate);
  const done = tasks.filter((task) => task.state === "done");
  const doneToday = done.filter((task) => task.doneToday);
  const earlier = done.filter((task) => !task.doneToday);
  const repeating = splitRepeating
    ? open.filter((task) => isRepeating(task.when))
    : [];
  const running = repeating.filter((task) => task.state !== "paused");
  const turnedOff = repeating.filter((task) => task.state === "paused");
  const oneOff = open.filter((task) => !repeating.includes(task));
  // A new task has no date, so it is typed where undated tasks begin and lands exactly there.
  const dated = oneOff.filter((task) => task.when.order !== undefined);
  const undated = oneOff.filter((task) => task.when.order === undefined);
  const isEmpty =
    open.length === 0 && doneToday.length === 0 && !showEarlier && !draftRow;

  return (
    <TaskSection
      id={id}
      title={title}
      count={open.length > 0 ? open.length : undefined}
      action={
        <div className="flex items-center gap-1">
          {earlier.length > 0 && (
            <GaiaButton
              size="sm"
              variant="quiet"
              tone="faint"
              hoverTone="bright"
              inset="tight"
              aria-expanded={showEarlier}
              onPress={() => setShowEarlier((shown) => !shown)}
              className="h-7 min-w-0 text-[13px] leading-[1.5]"
            >
              {showEarlier ? "Hide completed" : `${earlier.length} completed`}
            </GaiaButton>
          )}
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
        </div>
      }
    >
      {isEmpty && (
        <p className="px-2 py-2 text-sm leading-6 text-zinc-500">{emptyLine}</p>
      )}
      <Rows
        tasks={dated}
        all={all}
        onToggleDone={onToggleDone}
        onOpen={onOpen}
      />
      {draftRow}
      <Rows
        tasks={[...undated, ...doneToday, ...(showEarlier ? earlier : [])]}
        all={all}
        onToggleDone={onToggleDone}
        onOpen={onOpen}
      />
      {repeating.length > 0 && (
        <>
          <div className="flex items-center justify-between px-2 pb-1 pt-6">
            <h3 className="text-[13px] font-medium text-zinc-500">
              Repeating workflows
            </h3>
            {turnedOff.length > 0 && running.length > 0 && (
              <GaiaButton
                size="sm"
                variant="quiet"
                tone="faint"
                hoverTone="bright"
                inset="tight"
                aria-expanded={showOff}
                onPress={() => setShowOff((shown) => !shown)}
                className="h-7 min-w-0 text-[13px] leading-[1.5]"
              >
                {showOff ? "Hide disabled" : `${turnedOff.length} disabled`}
              </GaiaButton>
            )}
          </div>
          <Rows
            tasks={
              // With nothing running, the disabled ones are the whole list, so they show.
              running.length === 0 || showOff
                ? [...running, ...turnedOff]
                : running
            }
            all={all}
            onToggleDone={onToggleDone}
            onOpen={onOpen}
          />
        </>
      )}
    </TaskSection>
  );
}
