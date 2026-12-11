"use client";

import { Input } from "@heroui/react";
import { Cancel01Icon, PlusSignIcon } from "@icons";
import { type KeyboardEvent, useEffect, useRef, useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";
import type { SubTask } from "@/types/features/todoTypes";
import TaskCheckbox from "./TaskCheckbox";
import { NEEDS } from "./taskIcons";
import { needOf, type Task } from "./taskModel";
import { checkDay } from "./whenModel";

type Update = (patch: Partial<Task>) => void;

/** Rows shown before "Show all": enough to read a task at a glance, few enough to stay calm. */
const VISIBLE_ROWS = 8;
/** Hiding fewer than this behind "Show all" costs a click and saves nothing. */
const MIN_HIDDEN = 3;

/** Every subtask row: one height, one inset, one hover, whoever owns it. */
const ROW =
  "group -mx-2 flex min-h-9 items-center gap-3 rounded-lg px-2 transition-colors hover:bg-white/[0.04] focus-within:bg-white/[0.04]";

const LEAD = "flex size-5 shrink-0 items-center justify-center";

/** A subtask's text: edited in place, 28px tall, so a row never moves when you click into it. */
export const subtaskField = (isDone: boolean, className?: string) =>
  inputVariants({
    variant: "inline",
    placeholder: "faint",
    className: toneVariants({
      tone: isDone ? "faint" : "bright",
      className: cn(
        "h-7 min-w-0 flex-1 text-sm",
        isDone && "line-through decoration-zinc-600",
        className,
      ),
    }),
  });

const newSubtask = (title = ""): SubTask => ({
  id: crypto.randomUUID(),
  title,
  completed: false,
  created_at: new Date().toISOString(),
});

/** Where a subtask GAIA owns stands, in a few words: what it needs from you first. */
function stateOf(child: Task): { text: string; needsYou: boolean } | undefined {
  if (child.state === "done") return undefined;
  const need = needOf(child);
  if (need) return { text: NEEDS[need].label, needsYou: true };
  if (child.state === "running") return { text: "Working", needsYou: false };
  if (child.state === "paused") return { text: "Stopped", needsYou: false };
  // GAIA's own latest line is a note to itself, too long for a row; the row says where it stands.
  if (child.state === "waiting") {
    const next = child.nextCheck ? checkDay(child.nextCheck) : undefined;
    const text =
      child.waitingOn === "sub_todos"
        ? "Waiting on its subtasks"
        : next
          ? `Waiting, checks again ${next}`
          : "Waiting";
    return { text, needsYou: false };
  }
  if (child.state === "scheduled")
    return { text: "Scheduled", needsYou: false };
  return undefined;
}

/**
 * A subtask GAIA owns: the same tick as yours finishes it, and clicking it opens it
 * as its own task. Under your to-do its second line names GAIA, so you know you
 * handed it over; under GAIA's own task that goes without saying.
 */
function GaiaRow({
  child,
  namesOwner,
  onOpen,
  onToggleDone,
}: {
  child: Task;
  namesOwner: boolean;
  onOpen: (task: Task) => void;
  onToggleDone: (task: Task) => void;
}) {
  const isDone = child.state === "done";
  const state = stateOf(child);
  const owner = namesOwner ? (isDone ? "Done by GAIA" : "GAIA") : undefined;
  const hasSecondLine = Boolean(owner || state);
  return (
    <div className={cn(ROW, hasSecondLine && "items-start py-1.5")}>
      <span className={cn(LEAD, hasSecondLine && "mt-0.5")}>
        <TaskCheckbox
          label={isDone ? `Reopen ${child.title}` : `Mark ${child.title} done`}
          isSelected={isDone}
          isSubtask
          onChange={() => onToggleDone(child)}
        />
      </span>
      <GaiaButton
        aria-label={`Open ${child.title}`}
        variant="text"
        inset="none"
        onPress={() => onOpen(child)}
        className={cn(
          "flex min-w-0 flex-1 flex-col items-start justify-center gap-0.5",
          hasSecondLine ? "h-auto min-h-0" : "h-9",
        )}
      >
        <span
          title={child.title}
          className={cn(
            "w-full truncate text-left text-sm leading-5",
            isDone
              ? "text-zinc-500 line-through decoration-zinc-600"
              : "text-zinc-200 group-hover:text-zinc-50",
          )}
        >
          {child.title}
        </span>
        {hasSecondLine && (
          <span
            title={[owner, state?.text].filter(Boolean).join(", ")}
            className="flex w-full min-w-0 items-center gap-1.5 text-left text-xs leading-4"
          >
            {owner && (
              <span className="shrink-0 font-medium text-zinc-400">
                {owner}
              </span>
            )}
            {owner && state && (
              <span
                aria-hidden
                className="size-0.5 shrink-0 rounded-full bg-zinc-600"
              />
            )}
            {state && (
              <span
                className={cn(
                  "min-w-0 truncate",
                  state.needsYou ? "text-amber-400" : "text-zinc-500",
                )}
              >
                {state.text}
              </span>
            )}
          </span>
        )}
      </GaiaButton>
    </div>
  );
}

/** A checklist line: yours to tick, edit in place or remove; on GAIA's task, GAIA's plan. */
function OwnRow({
  item,
  isEditable,
  inputRef,
  onToggle,
  onEdit,
  onKeyDown,
  onRemove,
}: {
  item: SubTask;
  isEditable: boolean;
  inputRef: (node: HTMLInputElement | null) => void;
  onToggle: (completed: boolean) => void;
  onEdit: (title: string) => void;
  onKeyDown: (event: KeyboardEvent) => void;
  onRemove: () => void;
}) {
  return (
    <div className={ROW}>
      <span className={LEAD}>
        <TaskCheckbox
          label={
            item.completed ? `Reopen ${item.title}` : `Mark ${item.title} done`
          }
          isSelected={item.completed}
          isSubtask
          onChange={onToggle}
        />
      </span>
      <Input
        ref={inputRef}
        aria-label="Subtask"
        title={item.title}
        value={item.title}
        readOnly={!isEditable}
        onChange={(event) => onEdit(event.target.value)}
        onKeyDown={onKeyDown}
        className={subtaskField(item.completed)}
      />
      {isEditable && (
        <GaiaButton
          isIconOnly
          size="sm"
          variant="text"
          tone="faint"
          hoverTone="bright"
          inset="none"
          aria-label={`Remove ${item.title}`}
          onPress={onRemove}
          className="size-5 min-w-5 shrink-0 opacity-0 group-hover:opacity-100 data-[focus-visible=true]:opacity-100"
        >
          <Cancel01Icon className="size-3.5" />
        </GaiaButton>
      )}
    </div>
  );
}

type Row =
  | { kind: "own"; item: SubTask; isDone: boolean; needsYou: false }
  | { kind: "gaia"; child: Task; isDone: boolean; needsYou: boolean };

/** What needs you first, then everything open, then what's done. */
function ordered(rows: Row[]): Row[] {
  const rank = (row: Row) => (row.isDone ? 2 : row.needsYou ? 0 : 1);
  return rows
    .map((row, index) => ({ row, index }))
    .sort((a, b) => rank(a.row) - rank(b.row) || a.index - b.index)
    .map(({ row }) => row);
}

/**
 * A task's subtasks, yours and GAIA's in one list, with one tick for all. A subtask
 * GAIA runs shows where it stands under its name and opens as its own task; under your
 * to-do it also carries GAIA's mark, like an assignee.
 */
export default function TaskSubtasks({
  task,
  update,
  childTasks,
  onOpen,
  onToggleDone,
  onAcceptOffer,
}: {
  task: Task;
  update: Update;
  /** Tasks whose parent_id is this one. */
  childTasks: Task[];
  onOpen: (task: Task) => void;
  onToggleDone: (task: Task) => void;
  /** Turns GAIA's offer into a subtask GAIA owns. */
  onAcceptOffer: (title: string) => void;
}) {
  const subtasks = task.checklist;
  const isYours = task.assignee === "you";
  const inputs = useRef(new Map<string, HTMLInputElement>());
  const [focusId, setFocusId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    if (!focusId) return;
    inputs.current.get(focusId)?.focus();
    setFocusId(null);
  }, [focusId]);

  const rows = ordered([
    ...subtasks.map(
      (item): Row => ({
        kind: "own",
        item,
        isDone: item.completed,
        needsYou: false,
      }),
    ),
    ...childTasks.map(
      (child): Row => ({
        kind: "gaia",
        child,
        isDone: child.state === "done",
        needsYou: Boolean(needOf(child)),
      }),
    ),
  ]);
  const doneCount = rows.filter((row) => row.isDone).length;
  const collapses = !showAll && rows.length > VISIBLE_ROWS + MIN_HIDDEN;
  const visible = collapses ? rows.slice(0, VISIBLE_ROWS) : rows;
  const hiddenCount = rows.length - visible.length;

  const setSubtasks = (checklist: SubTask[]) => update({ checklist });
  const patch = (id: string, change: Partial<SubTask>) =>
    setSubtasks(
      subtasks.map((item) => (item.id === id ? { ...item, ...change } : item)),
    );

  const addAfter = (item: SubTask) => {
    const next = newSubtask();
    const at = subtasks.findIndex((other) => other.id === item.id);
    setSubtasks([
      ...subtasks.slice(0, at + 1),
      next,
      ...subtasks.slice(at + 1),
    ]);
    setFocusId(next.id);
  };

  const remove = (item: SubTask) => {
    const at = subtasks.findIndex((other) => other.id === item.id);
    setSubtasks(subtasks.filter((other) => other.id !== item.id));
    const neighbour = subtasks[at - 1] ?? subtasks[at + 1];
    if (neighbour) setFocusId(neighbour.id);
  };

  const onKeyDown = (event: KeyboardEvent, item: SubTask) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addAfter(item);
    }
    if (event.key === "Backspace" && item.title === "") {
      event.preventDefault();
      remove(item);
    }
  };

  const hasRows = rows.length > 0 || Boolean(task.offer);
  if (!hasRows && !isYours) return null;

  return (
    <section aria-label="Subtasks">
      {rows.length > 0 && (
        <h3 className="flex items-baseline gap-2 pb-1 text-[13px] font-medium text-zinc-500">
          Subtasks
          <span className="font-normal tabular-nums text-zinc-600">
            {doneCount}/{rows.length}
          </span>
        </h3>
      )}

      <div className="space-y-0.5">
        {visible.map((row) =>
          row.kind === "own" ? (
            <OwnRow
              key={row.item.id}
              item={row.item}
              isEditable={isYours}
              inputRef={(node) => {
                if (node) inputs.current.set(row.item.id, node);
                else inputs.current.delete(row.item.id);
              }}
              onToggle={(completed) => patch(row.item.id, { completed })}
              onEdit={(title) => patch(row.item.id, { title })}
              onKeyDown={(event) => onKeyDown(event, row.item)}
              onRemove={() => remove(row.item)}
            />
          ) : (
            <GaiaRow
              key={row.child.id}
              child={row.child}
              namesOwner={isYours}
              onOpen={onOpen}
              onToggleDone={onToggleDone}
            />
          ),
        )}

        {hiddenCount > 0 && (
          <GaiaButton
            size="sm"
            variant="text"
            tone="faint"
            hoverTone="bright"
            inset="none"
            onPress={() => setShowAll(true)}
            className="h-9 min-w-0 justify-start text-[13px]"
          >
            Show all {rows.length}
          </GaiaButton>
        )}

        {task.offer && (
          <div className={cn(ROW, "items-start py-2 hover:bg-transparent")}>
            <span className={cn(LEAD, "mt-0.5")}>
              <span
                aria-hidden
                className="size-4 rounded-full border border-dashed border-zinc-600"
              />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm leading-5 text-zinc-300">{task.offer}</p>
              <p className="pt-0.5 text-xs leading-4 text-zinc-500">
                GAIA can do this for you
              </p>
              <div className="-ml-2 flex items-center">
                <GaiaButton
                  size="sm"
                  variant="quiet"
                  tone="accent"
                  inset="tight"
                  onPress={() => task.offer && onAcceptOffer(task.offer)}
                  className="h-7 min-w-0 text-[13px]"
                >
                  Let GAIA do it
                </GaiaButton>
                <GaiaButton
                  size="sm"
                  variant="quiet"
                  tone="faint"
                  inset="tight"
                  onPress={() => update({ offer: undefined })}
                  className="h-7 min-w-0 text-[13px]"
                >
                  Dismiss
                </GaiaButton>
              </div>
            </div>
          </div>
        )}

        {isYours && (
          <div className={ROW}>
            <span className={cn(LEAD, "text-zinc-600")}>
              <PlusSignIcon className="size-4" />
            </span>
            <Input
              aria-label="Add a subtask"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || !draft.trim()) return;
                setSubtasks([...subtasks, newSubtask(draft.trim())]);
                setDraft("");
              }}
              placeholder="Add a subtask"
              className={subtaskField(false)}
            />
          </div>
        )}
      </div>
    </section>
  );
}
