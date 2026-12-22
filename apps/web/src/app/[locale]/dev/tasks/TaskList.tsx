"use client";

import { PlusSignIcon, RepeatIcon } from "@icons";
import { createContext, type ReactNode, useContext, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { appName } from "../marketplace/appModel";
import TaskRow from "./TaskRow";
import TaskSection from "./TaskSection";
import { isRepeating, type Task } from "./taskModel";
import { sorted, type TaskView } from "./viewModel";

/** The id of the task open in the sidebar, so its row can show as selected. */
export const SelectedTask = createContext<string | undefined>(undefined);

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
 * older finished ones when the view asks for them. Repeating tasks, which never
 * finish, sit under their own label.
 */
export function OwnerSection({
  id,
  title,
  tasks,
  all,
  view,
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
  view: TaskView;
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  onNew: () => void;
  /** A to-do being typed, shown above this section's rows. */
  draftRow?: ReactNode;
}) {
  const [showsOff, setShowsOff] = useState(false);
  const isSearching = view.query.trim() !== "";
  const open = sorted(
    tasks.filter((task) => task.state !== "done"),
    view.sort,
  );
  const done = tasks.filter((task) => task.state === "done");
  const doneToday = done.filter((task) => task.doneToday);
  const earlier =
    view.showDone || isSearching ? done.filter((task) => !task.doneToday) : [];
  const repeating = open.filter((task) => isRepeating(task.when));
  const running = repeating.filter((task) => task.state !== "paused");
  const turnedOff = repeating.filter((task) => task.state === "paused");
  // With nothing running, the ones switched off are the whole list, so they show.
  const isOffListed = view.showOff || isSearching || running.length === 0;
  const shownRepeating =
    isOffListed || showsOff ? [...running, ...turnedOff] : running;
  const oneOff = open.filter((task) => !repeating.includes(task));
  // By date, a new task is typed where undated ones begin and lands there; otherwise on top.
  const dated =
    view.sort === "due"
      ? oneOff.filter((task) => task.when.order !== undefined)
      : [];
  const undated = oneOff.filter((task) => !dated.includes(task));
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
      <Rows
        tasks={dated}
        all={all}
        onToggleDone={onToggleDone}
        onOpen={onOpen}
      />
      {draftRow}
      <Rows
        tasks={[...undated, ...doneToday, ...earlier]}
        all={all}
        onToggleDone={onToggleDone}
        onOpen={onOpen}
      />
      {shownRepeating.length > 0 && (
        <>
          <h3 className="flex items-center gap-3 px-2 pt-6 pb-1 text-[13px] font-medium text-zinc-400">
            <span className="flex w-7 shrink-0 justify-center">
              <RepeatIcon className="size-3.5" />
            </span>
            Repeating
          </h3>
          <Rows
            tasks={shownRepeating}
            all={all}
            onToggleDone={onToggleDone}
            onOpen={onOpen}
          />
          {turnedOff.length > 0 && !isOffListed && (
            <GaiaButton
              size="sm"
              variant="text"
              inset="none"
              tone="faint"
              hoverTone="bright"
              aria-expanded={showsOff}
              onPress={() => setShowsOff(!showsOff)}
              className="ml-12 h-8 min-w-0 text-[13px]"
            >
              {showsOff ? "Hide disabled" : `${turnedOff.length} disabled`}
            </GaiaButton>
          )}
        </>
      )}
    </TaskSection>
  );
}
