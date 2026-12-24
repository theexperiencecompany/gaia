"use client";

import { Chip } from "@heroui/react";
import {
  CalendarCheckOut01Icon,
  CheckmarkCircle02Icon,
  Delete02Icon,
  Flag02Icon,
  Folder02Icon,
  PlusSignIcon,
  Tag01Icon,
  ZapIcon,
} from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { FIXED_LOCALE, formatDay } from "@shared/utils";
import { formatDistanceToNow } from "date-fns";
import { useMemo, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { shapeVariants } from "@/components/shared/shape";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { iconTilt } from "@/utils/iconTilt";
import {
  DEMO_PROJECTS,
  DEMO_TODOS,
  type DemoTodo,
  type DemoWorkflowStep,
} from "./todosDemoConstants";

const priorityRingColors = {
  high: "border-danger",
  medium: "border-warning",
  low: "border-tag-blue",
  none: "border-ink-ghost",
} as const;

const priorityChipClassNames = {
  high: "text-danger bg-danger-soft",
  medium: "text-warning bg-warning-soft",
  low: "text-tag-blue bg-tag-blue-soft",
  none: "text-ink-faint",
} as const;

function formatDueDate(dateString: string): string {
  return formatDay(dateString, "day", FIXED_LOCALE);
}

function isDueToday(dateString: string): boolean {
  const date = new Date(dateString);
  const today = new Date();
  return (
    date.getFullYear() === today.getFullYear() &&
    date.getMonth() === today.getMonth() &&
    date.getDate() === today.getDate()
  );
}

function isOverdue(dateString: string): boolean {
  const date = new Date(dateString);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  date.setHours(0, 0, 0, 0);
  return date < today;
}

type DueState = "today" | "overdue" | "upcoming";

function dueState(dateString: string): DueState {
  if (isDueToday(dateString)) return "today";
  return isOverdue(dateString) ? "overdue" : "upcoming";
}

const DUE_CHIP_COLOR = {
  today: "success",
  overdue: "danger",
  upcoming: "default",
} as const;

const DUE_FIELD_COLOR: Record<DueState, string | undefined> = {
  today: "var(--color-success)",
  overdue: "var(--color-danger)",
  upcoming: undefined,
};

function DemoTodoItem({
  todo,
  isSelected,
  onClick,
}: Readonly<{
  todo: DemoTodo;
  isSelected: boolean;
  onClick: () => void;
}>) {
  const project = DEMO_PROJECTS.find((p) => p.id === todo.project_id);

  return (
    <button
      type="button"
      className={`block w-full cursor-pointer p-4 pl-5 text-left transition-all hover:bg-tint ${isSelected ? "bg-accent-wash" : ""} ${todo.completed ? "opacity-30" : ""}`}
      onClick={onClick}
    >
      <div className="flex h-full items-start gap-3">
        {/* Checkbox circle */}
        <div
          className={`mt-1 flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-full border-2 border-dashed ${priorityRingColors[todo.priority]}`}
        >
          {todo.completed && (
            <div className="h-full w-full rounded-full bg-success" />
          )}
        </div>

        {/* Content */}
        <div className="min-w-0 flex-1">
          <h4
            className={`text-base font-medium ${todo.completed ? "text-ink-faint line-through" : ""}`}
          >
            {todo.title}
          </h4>
          {todo.description && (
            <p className="mt-1 text-xs text-ink-faint">{todo.description}</p>
          )}

          {/* Metadata chips */}
          <div className="mt-2 flex flex-wrap items-center gap-1">
            {todo.due_date && (
              <Chip
                className={shapeVariants({
                  shape: "sm",
                  className: toneVariants({
                    tone: "muted",
                    className: "flex items-center",
                  }),
                })}
                size="sm"
                color={DUE_CHIP_COLOR[dueState(todo.due_date)]}
                variant="soft"
              >
                <CalendarCheckOut01Icon
                  width={16}
                  height={16}
                  className="mx-1"
                />
                <Chip.Label>{formatDueDate(todo.due_date)}</Chip.Label>
              </Chip>
            )}

            {todo.priority !== "none" && (
              <Chip
                size="sm"
                variant="soft"
                className={shapeVariants({
                  shape: "sm",
                  className: `px-2 ${priorityChipClassNames[todo.priority]}`,
                })}
              >
                <Flag02Icon width={15} height={15} className="mx-1" />
                <Chip.Label>
                  {todo.priority.charAt(0).toUpperCase() +
                    todo.priority.slice(1)}
                </Chip.Label>
              </Chip>
            )}

            {project && (
              <Chip
                className={shapeVariants({
                  shape: "sm",
                  className: toneVariants({ isPicked: true }),
                })}
                size="sm"
                variant="soft"
                style={{ "--picked": project.color }}
              >
                <Folder02Icon width={15} height={15} className="mx-1" />
                <Chip.Label>{project.name}</Chip.Label>
              </Chip>
            )}

            {todo.labels.map((label) => (
              <Chip
                key={label}
                size="sm"
                variant="soft"
                className={shapeVariants({
                  shape: "sm",
                  className: toneVariants({
                    tone: "muted",
                    className: "flex items-center",
                  }),
                })}
              >
                <Tag01Icon width={17} height={17} className="mx-1" />
                <Chip.Label>
                  {label.charAt(0).toUpperCase() + label.slice(1)}
                </Chip.Label>
              </Chip>
            ))}

            {todo.subtasks.length > 0 && (
              <Chip
                size="sm"
                variant="soft"
                className={shapeVariants({
                  shape: "sm",
                  className: toneVariants({ tone: "muted" }),
                })}
              >
                <CheckmarkCircle02Icon
                  width={15}
                  height={15}
                  className="mx-1"
                />
                <Chip.Label>
                  {todo.subtasks.filter((s) => s.completed).length}/
                  {todo.subtasks.length} checklist
                </Chip.Label>
              </Chip>
            )}
          </div>
        </div>

        {/* Workflow category icons */}
        {todo.workflow_categories && todo.workflow_categories.length > 0 && (
          <div className="flex min-h-8 items-center -space-x-1.5 self-center">
            {todo.workflow_categories.slice(0, 3).map((category, index) => {
              const IconComponent = getToolCategoryIcon(category, {
                width: 22,
                height: 22,
              });
              return IconComponent ? (
                <div
                  key={category}
                  className="relative flex min-w-7 items-center justify-center"
                  style={{
                    rotate: iconTilt(index, todo.workflow_categories!.length),
                    zIndex: index,
                  }}
                >
                  {IconComponent}
                </div>
              ) : null;
            })}
          </div>
        )}
      </div>
    </button>
  );
}

function DemoFieldChip({
  icon,
  label,
  color,
}: Readonly<{
  icon: React.ReactNode;
  label?: string;
  color?: string;
}>) {
  return (
    <button
      type="button"
      className={`flex h-7 items-center gap-1 rounded-lg px-2 text-xs transition-colors ${color ? "bg-picked-soft text-picked" : "bg-card text-ink-faint"} hover:bg-tint cursor-pointer`}
      style={{ "--picked": color }}
    >
      {icon}
      {label && <span className="truncate">{label}</span>}
      <ChevronDown width={12} height={12} className="shrink-0 opacity-50" />
    </button>
  );
}

function DemoWorkflowSteps({ steps }: Readonly<{ steps: DemoWorkflowStep[] }>) {
  return (
    <div className="relative">
      {/* Gradient connector line */}
      <div className="absolute left-3.25 top-4 bottom-4 w-0.5 bg-linear-to-b from-accent via-accent to-transparent" />
      <div className="space-y-4">
        {steps.map((step, index) => {
          const IconComponent = getToolCategoryIcon(step.category, {
            width: 16,
            height: 16,
          });
          return (
            <div key={step.id} className="flex items-start gap-3">
              {/* Numbered dot */}
              <div className="relative z-10 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-accent bg-accent-soft backdrop-blur-sm">
                <span className="text-xs font-medium text-accent">
                  {index + 1}
                </span>
              </div>
              {/* Step content */}
              <div className="flex-1 space-y-1 pt-0.5">
                <div className="flex items-center gap-2">
                  <Chip size="sm" variant="soft" className="h-6 text-xs">
                    {IconComponent}
                    <Chip.Label>
                      {step.category
                        .replace(/([a-z])([A-Z])/g, "$1 $2")
                        .replace(/_/g, " ")
                        .replace(/\b\w/g, (c) => c.toUpperCase())}
                    </Chip.Label>
                  </Chip>
                </div>
                <p className="text-xs font-medium text-ink">{step.title}</p>
                <p className="text-xs leading-relaxed text-ink-muted">
                  {step.description}
                </p>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Field chips row, dropdown style like the real TodoFieldsRow. */
function DemoTodoFieldChips({ todo }: Readonly<{ todo: DemoTodo }>) {
  const project = DEMO_PROJECTS.find((p) => p.id === todo.project_id);

  const priorityColor = {
    high: "var(--color-danger)",
    medium: "var(--color-warning)",
    low: "var(--color-tag-blue)",
    none: undefined,
  }[todo.priority];

  const labelWord = todo.labels.length > 1 ? "labels" : "label";

  return (
    <div className="flex flex-wrap gap-1.5 py-2">
      <DemoFieldChip
        icon={
          <Folder02Icon
            width={16}
            height={16}
            className="text-picked"
            style={{ "--picked": project?.color || "var(--color-ink-faint)" }}
          />
        }
        label={project?.name}
        color={project ? "var(--color-tag-blue)" : undefined}
      />
      <DemoFieldChip
        icon={
          <Flag02Icon
            width={16}
            height={16}
            className="text-picked"
            style={{ "--picked": priorityColor || "var(--color-ink-faint)" }}
          />
        }
        label={
          todo.priority !== "none"
            ? todo.priority.charAt(0).toUpperCase() + todo.priority.slice(1)
            : undefined
        }
        color={priorityColor}
      />
      <DemoFieldChip
        icon={<CalendarCheckOut01Icon width={16} height={16} />}
        label={todo.due_date ? formatDueDate(todo.due_date) : undefined}
        color={
          todo.due_date ? DUE_FIELD_COLOR[dueState(todo.due_date)] : undefined
        }
      />
      <DemoFieldChip
        icon={<Tag01Icon width={16} height={16} />}
        label={
          todo.labels.length > 0
            ? `${todo.labels.length} ${labelWord}`
            : undefined
        }
        color={todo.labels.length > 0 ? "var(--color-tag-blue)" : undefined}
      />
    </div>
  );
}

function DemoTodoSidebar({
  todo,
  onClose,
}: Readonly<{
  todo: DemoTodo;
  onClose: () => void;
}>) {
  return (
    <div className="flex h-full w-75 shrink-0 flex-col border-l border-line bg-page">
      <div className="flex shrink-0 items-center justify-end px-3 pt-2">
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="flex h-7 w-7 items-center justify-center rounded-md text-ink-faint transition-colors hover:bg-tint hover:text-ink-body"
        >
          ✕
        </button>
      </div>
      <div className="flex-1 overflow-y-auto pl-6 pr-3 pt-2">
        <div className="space-y-4">
          {/* Checkbox + Title */}
          <div className="flex items-start gap-1">
            <div
              className={`mt-1.5 flex h-5.5 w-5.5 shrink-0 items-center justify-center rounded-full border-2 border-dashed ${priorityRingColors[todo.priority]}`}
            >
              {todo.completed && (
                <div className="h-full w-full rounded-full bg-success" />
              )}
            </div>
            <h2
              className={`cursor-pointer text-2xl leading-tight font-medium transition-colors hover:text-ink ${todo.completed ? "text-ink-faint line-through" : "text-ink"}`}
            >
              {todo.title}
            </h2>
          </div>

          {/* Description */}
          <p
            className={`cursor-pointer text-sm leading-relaxed transition-colors hover:text-ink-body ${todo.completed ? "text-ink-ghost" : "text-ink-muted"}`}
          >
            {todo.description || "Add a description..."}
          </p>

          <DemoTodoFieldChips todo={todo} />

          {/* Checklist section */}
          <div className="border-y border-line py-4">
            <div className="flex items-center justify-between mb-2">
              <span className="text-sm font-medium text-ink-body">
                Checklist
                {todo.subtasks.length > 0 &&
                  ` (${todo.subtasks.filter((s) => s.completed).length}/${todo.subtasks.length})`}
              </span>
            </div>
            {todo.subtasks.map((st) => (
              <div
                key={st.id}
                className="flex items-center gap-2 rounded-lg p-2 hover:bg-tint"
              >
                <div
                  className={`h-3.5 w-3.5 shrink-0 rounded-full border ${st.completed ? "border-success bg-success" : "border-dashed border-ink-ghost"}`}
                />
                <span
                  className={`text-sm ${st.completed ? "text-ink-faint line-through" : "text-ink-body"}`}
                >
                  {st.title}
                </span>
              </div>
            ))}
            {/* Add checklist item placeholder */}
            <div className="mt-2 flex items-center gap-2 rounded-lg px-2 py-1.5">
              <PlusSignIcon width={14} height={14} className="text-ink-ghost" />
              <span className="text-sm text-ink-ghost">
                Add checklist item...
              </span>
            </div>
          </div>

          {/* Workflow section */}
          {todo.workflow_steps && todo.workflow_steps.length > 0 && (
            <div className="space-y-3">
              <div className="flex items-center gap-1.5">
                <ZapIcon width={16} height={16} className="text-ink-muted" />
                <span className="text-sm font-normal text-ink-muted">
                  Suggested Workflow
                </span>
              </div>
              <DemoWorkflowSteps steps={todo.workflow_steps} />
            </div>
          )}
        </div>
      </div>

      {/* Footer: created date + delete */}
      <div className="flex items-center justify-between p-3">
        <span className="text-xs text-ink-ghost">
          Created{" "}
          {formatDistanceToNow(new Date(todo.created_at), {
            addSuffix: true,
          })}
        </span>
        <GaiaButton
          variant="danger-soft"
          isIconOnly
          size="sm"
          aria-label="Delete todo"
        >
          <Delete02Icon className="size-5" />
        </GaiaButton>
      </div>
    </div>
  );
}

export default function DemoTodosView() {
  const [selectedTodo, setSelectedTodo] = useState<DemoTodo | null>(null);

  const sortedTodos = useMemo(() => {
    const priorityOrder = { high: 0, medium: 1, low: 2, none: 3 };
    return [...DEMO_TODOS].sort((a, b) => {
      if (a.completed !== b.completed) return a.completed ? 1 : -1;
      return priorityOrder[a.priority] - priorityOrder[b.priority];
    });
  }, []);

  return (
    <div className="flex h-full w-full">
      {/* Main todo list */}
      <div className="min-w-0 flex-1 overflow-y-auto px-4">
        <div className="w-full space-y-1 divide-y divide-line py-4">
          {sortedTodos.map((todo) => (
            <DemoTodoItem
              key={todo.id}
              todo={todo}
              isSelected={selectedTodo?.id === todo.id}
              onClick={() =>
                setSelectedTodo(selectedTodo?.id === todo.id ? null : todo)
              }
            />
          ))}
        </div>
      </div>

      {/* Right sidebar - only when a todo is selected */}
      {selectedTodo && (
        <DemoTodoSidebar
          todo={selectedTodo}
          onClose={() => setSelectedTodo(null)}
        />
      )}
    </div>
  );
}
