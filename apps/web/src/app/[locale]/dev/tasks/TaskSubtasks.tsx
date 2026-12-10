"use client";

import { Input, Tooltip } from "@heroui/react";
import { Cancel01Icon, PlusSignIcon } from "@icons";
import { type KeyboardEvent, useEffect, useRef, useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";
import type { SubTask } from "@/types/features/todoTypes";
import TaskCheckbox from "./TaskCheckbox";
import { GaiaMark } from "./TaskIconTile";
import { NEEDS } from "./taskIcons";
import { needOf, type Task } from "./taskModel";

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
  if (child.status) return { text: child.status, needsYou: false };
  if (child.state === "scheduled")
    return { text: "Scheduled", needsYou: false };
  return undefined;
}

/** GAIA's avatar at the end of a row: the one sign of who owns it, as an assignee is shown. */
function OwnerMark({ isDone }: { isDone: boolean }) {
  return (
    <Tooltip delay={300}>
      <Tooltip.Trigger
        aria-label="GAIA's subtask"
        render={(props) => (
          <span
            {...props}
            className="flex size-5 shrink-0 items-center justify-center"
          />
        )}
      >
        <span className={cn("flex", isDone && "opacity-50")}>
          <GaiaMark size={16} />
        </span>
      </Tooltip.Trigger>
      <Tooltip.Content placement="top">
        {isDone ? "Done by GAIA" : "GAIA is on this"}
      </Tooltip.Content>
    </Tooltip>
  );
}

/** A subtask GAIA owns: tick it to mark it done, click it to open it as its own task. */
function GaiaRow({
  child,
  onOpen,
  onToggleDone,
  showOwner,
}: {
  child: Task;
  onOpen: (task: Task) => void;
  onToggleDone: (task: Task) => void;
  /** Under your own to-do, GAIA's mark says this one is GAIA's; under GAIA's task it goes unsaid. */
  showOwner: boolean;
}) {
  const isDone = child.state === "done";
  const state = stateOf(child);
  return (
    <div className={cn(ROW, state && "items-start py-1.5")}>
      <span className={cn(LEAD, state && "mt-0.5")}>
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
          state ? "h-auto min-h-0" : "h-9",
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
        {state && (
          <span
            title={state.text}
            className={cn(
              "w-full truncate text-left text-xs leading-4",
              state.needsYou ? "text-amber-400" : "text-zinc-500",
            )}
          >
            {state.text}
          </span>
        )}
      </GaiaButton>
      {showOwner && (
        <span className={cn(state && "mt-0.5")}>
          <OwnerMark isDone={isDone} />
        </span>
      )}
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
              onOpen={onOpen}
              onToggleDone={onToggleDone}
              showOwner={isYours}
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
              <GaiaMark size={16} />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm leading-6 text-zinc-400">{task.offer}</p>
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
